"""Validation orchestrator — the main entry points for document validation.

``find_errors`` and ``find_errors_from_string`` are the public API.
"""

from __future__ import annotations

import dataclasses
import logging
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from ruamel.yaml.constructor import DuplicateKeyError
from ruamel.yaml.error import MarkedYAMLError
from ruamel.yaml.error import YAMLError as RuamelYAMLError

from docassemble_lsp.core.accessibility import find_accessibility_findings
from docassemble_lsp.core.files import templates_dir_for_path
from docassemble_lsp.core.jinja import (
    JinjaIssue,
    contains_jinja_syntax,
    contains_placeholder,
    contains_unresolved_include,
    has_jinja_header,
    preprocess_jinja,
)
from docassemble_lsp.core.line_helpers import (
    _is_internal_metadata_key,
    _lc_key_line,
    _relative_value_line,
)
from docassemble_lsp.core.messages import MessageCode
from docassemble_lsp.core.python_paths import (
    path_from_uri_or_path,
    resolve_package_qualified_path_with_base,
)
from docassemble_lsp.core.question_ids import (
    has_usable_id,
    has_usable_question_text,
    shorten_question_text,
    usable_id,
)
from docassemble_lsp.core.validation.blocks import (
    _absolute_document_line,
    _allowed_top_level_keys,
    _detect_file_wide_tagged_pdf,
    _extract_yaml_parse_problem_line,
    _find_unmatched_interview_order_references,
    _format_missing_jinja_header_error,
    _format_yaml_parse_error,
    _get_case_insensitive,
    _lowercase_key_map,
    _make_yaml_parser,
    _map_rendered_lines_to_source_lines,
    _relative_top_level_error_line,
    _relative_unknown_key_line,
    _rewrite_yaml_parse_error_lines,
    _source_line_for,
    _with_line_metadata,
    _yaml_error,
    big_dict,
    types_of_blocks,
)
from docassemble_lsp.core.validation.fields import (
    _contains_mako_syntax,
    _normalize_validator_error,
)
from docassemble_lsp.core.validation.table import validate_table_block_in_doc
from docassemble_lsp.core.validation_config import RuntimeOptions, YAMLError
from docassemble_lsp.core.workspace import WorkspaceIndex
from docassemble_lsp.core.yaml_parsing import (
    DOCUMENT_MATCH,
    normalize_yaml_document_for_parser,
)
from docassemble_lsp.core.yaml_shared import (
    _ATTACHMENT_FILE_KEYS,
    _BLOCK_SCALAR_MARKERS,
    _EVENT_REFERENCE_KEYS,
    _FILE_REFERENCE_KEYS,
    _FILE_REFERENCE_LIST_PARENTS,
    _KEY_VALUE_RE,
    _LIST_ITEM_VALUE_RE,
    _PYTHON_BLOCK_KEYS,
    _PYTHON_MODULE_REFERENCE_KEYS,
    _clean_value_and_range,
    _document_lines,
    _iter_block_scalar_regions,
    _iter_mako_block_regions,
    _precompute_parent_keys,
)

logger = logging.getLogger(__name__)


def _record_def_mako(
    def_name: Any, mako_val: Any, seen_defs: dict[str, list[str]]
) -> None:
    if not isinstance(def_name, str):
        return
    mako_items = mako_val if isinstance(mako_val, list) else [mako_val]
    bucket = seen_defs.setdefault(def_name, [])
    for item in mako_items:
        if isinstance(item, str):
            bucket.append(item)


def _collect_defs_from_yaml_source(
    source_text: str,
    *,
    source_path: Path,
    workspace_sources: Mapping[Path, str],
    search_roots: list[Path],
    seen_defs: dict[str, list[str]],
    visited_paths: set[Path],
) -> None:
    resolved_source = source_path.resolve()
    if resolved_source in visited_paths:
        return
    visited_paths.add(resolved_source)

    parser = _make_yaml_parser()
    for section in DOCUMENT_MATCH.split(source_text):
        normalized = normalize_yaml_document_for_parser(section)
        if not normalized.strip():
            continue
        try:
            parsed = parser.load(normalized)
        except RuamelYAMLError as exc:
            logger.debug(
                "Skipping unparseable included YAML section in %s: %s",
                resolved_source,
                exc,
            )
            continue
        if not isinstance(parsed, Mapping):
            continue
        doc = _with_line_metadata(parsed)
        keys_lower = _lowercase_key_map(doc)
        if "include" in keys_lower:
            _collect_defs_from_include_value(
                doc.get(keys_lower["include"]),
                base_path=resolved_source,
                workspace_sources=workspace_sources,
                search_roots=search_roots,
                seen_defs=seen_defs,
                visited_paths=visited_paths,
            )
        if "def" in keys_lower and "mako" in keys_lower:
            _record_def_mako(
                doc.get(keys_lower["def"]),
                doc.get(keys_lower["mako"]),
                seen_defs,
            )


def _resolve_package_include_from_sources(
    cleaned: str,
    *,
    search_roots: list[Path],
    workspace_sources: Mapping[Path, str],
) -> Path | None:
    resolved = resolve_package_qualified_path_with_base(
        cleaned, search_roots, relative_base="data/questions"
    )
    if resolved is not None and resolved in workspace_sources:
        return resolved

    # Also resolve package-qualified includes that exist only as in-memory
    # WorkspaceIndex overlays (not yet written to disk).
    colon_idx = cleaned.find(":")
    if colon_idx == -1:
        return None
    package_name = cleaned[:colon_idx].strip().strip("'\"")
    file_path = cleaned[colon_idx + 1 :].strip().strip("'\"")
    if not package_name or not file_path:
        return None
    if not file_path.startswith("data/"):
        file_path = f"data/questions/{file_path}"
    expected_suffix = tuple(package_name.split(".")) + tuple(
        part for part in Path(file_path).parts if part not in ("", ".")
    )
    if not expected_suffix or ".." in expected_suffix:
        return None
    for candidate_path in workspace_sources:
        if candidate_path.parts[-len(expected_suffix) :] == expected_suffix:
            return candidate_path
    return None


def _collect_defs_from_include_value(
    include_val: Any,
    *,
    base_path: Path | None,
    workspace_sources: Mapping[Path, str],
    search_roots: list[Path],
    seen_defs: dict[str, list[str]],
    visited_paths: set[Path],
) -> None:
    if not workspace_sources:
        return
    entries = include_val if isinstance(include_val, list) else [include_val]
    for entry in entries:
        if not isinstance(entry, str) or not entry.strip():
            continue
        cleaned = entry.strip()
        target_path: Path | None = None
        if ":" in cleaned:
            target_path = _resolve_package_include_from_sources(
                cleaned,
                search_roots=search_roots,
                workspace_sources=workspace_sources,
            )
        elif base_path is not None:
            candidate = (base_path.parent / cleaned).resolve()
            if candidate in workspace_sources:
                target_path = candidate
        if target_path is None:
            continue
        target_source = workspace_sources.get(target_path)
        if target_source is None:
            continue
        _collect_defs_from_yaml_source(
            target_source,
            source_path=target_path,
            workspace_sources=workspace_sources,
            search_roots=search_roots,
            seen_defs=seen_defs,
            visited_paths=visited_paths,
        )


def _is_url_action(value: str) -> bool:
    """Return True for URL-style action values that cannot name an event.

    docassemble documents action buttons whose action begins with ``http://``,
    ``https://``, ``/``, ``?``, or ``javascript:`` as hyperlinks. The scheme
    forms contain ``:`` and are filtered before this check; event names are
    Python variable paths, so ``/`` and ``?`` prefixes are never events.
    """
    return value.startswith(("/", "?"))


def _validate_cross_document(
    full_content: str,
    current_path: Path,
    input_file: str | None,
    workspace_index: WorkspaceIndex,
) -> list[YAMLError]:
    from docassemble_lsp.core.definitions import _event_helper_occurrences
    from docassemble_lsp.core.python_modules import resolve_python_module_path
    from docassemble_lsp.core.python_paths import (
        docassemble_package_name,
        normalize_module_name,
    )

    def _module_path(value: str) -> Path | None:
        try:
            mname = normalize_module_name(value, current_path)
            if mname is not None:
                return resolve_python_module_path(mname, current_path, workspace_index)
        except Exception:
            logger.exception("Failed to resolve module path for %r", value)
        return None

    errors: list[YAMLError] = []
    lines = _document_lines(full_content)
    templates_dir = workspace_index.templates_dir_for(current_path)
    if templates_dir is None:
        templates_dir = templates_dir_for_path(current_path)
    parents = _precompute_parent_keys(full_content)
    own_package = (
        docassemble_package_name(current_path) if current_path is not None else None
    )

    for line_index, text in enumerate(lines):
        key_match = _KEY_VALUE_RE.match(text)
        if key_match is not None:
            key_name = key_match.group(2).strip()
            raw_value = key_match.group(3)
            value, _, _ = _clean_value_and_range(
                raw_value, key_match.start(3), key_match.end(3)
            )
            if not value or ":" in value or value in _BLOCK_SCALAR_MARKERS:
                continue
            if contains_placeholder(value):
                # The value came from a server-supplied Jinja variable, so it
                # cannot be resolved against the rest of the interview.
                continue

            if key_name in _EVENT_REFERENCE_KEYS:
                if (
                    not _contains_mako_syntax(value)
                    and not _is_url_action(value)
                    and value not in workspace_index.all_event_names
                ):
                    errors.append(
                        _yaml_error(
                            code=MessageCode.CROSS_DOC_UNDEFINED_EVENT,
                            line_number=line_index + 1,
                            file_name=input_file or str(current_path),
                            name=value,
                        )
                    )
                continue

            if key_name == "usedefs":
                if value not in workspace_index.all_def_names:
                    errors.append(
                        _yaml_error(
                            code=MessageCode.CROSS_DOC_UNDEFINED_DEF,
                            line_number=line_index + 1,
                            file_name=input_file or str(current_path),
                            name=value,
                        )
                    )
                continue

            if key_name in _PYTHON_MODULE_REFERENCE_KEYS:
                if own_package is not None:
                    mname = normalize_module_name(value, current_path)
                    if (
                        mname is not None
                        and not mname.startswith(f"{own_package}.")
                        and mname != own_package
                    ):
                        continue
                if _module_path(value) is None:
                    errors.append(
                        _yaml_error(
                            code=MessageCode.CROSS_DOC_MISSING_FILE,
                            line_number=line_index + 1,
                            file_name=input_file or str(current_path),
                            path=value,
                        )
                    )
                continue

            if (
                key_name in _FILE_REFERENCE_KEYS
                or key_name in _FILE_REFERENCE_LIST_PARENTS
            ):
                if key_name == "translations":
                    continue
                if ":" not in value:
                    resolved = (current_path.parent / value).resolve()
                    if (
                        not resolved.exists()
                        and key_name in _ATTACHMENT_FILE_KEYS
                        and templates_dir is not None
                    ):
                        resolved = (templates_dir / value).resolve()
                    if not resolved.exists():
                        code = (
                            MessageCode.CROSS_DOC_MISSING_TEMPLATE
                            if key_name in _ATTACHMENT_FILE_KEYS
                            else MessageCode.CROSS_DOC_MISSING_FILE
                        )
                        errors.append(
                            _yaml_error(
                                code=code,
                                line_number=line_index + 1,
                                file_name=input_file or str(current_path),
                                path=value,
                            )
                        )
                continue

        list_match = _LIST_ITEM_VALUE_RE.match(text)
        if list_match is not None:
            raw_value = list_match.group(2)
            value, _, _ = _clean_value_and_range(
                raw_value, list_match.start(2), list_match.end(2)
            )
            if not value or ":" in value:
                continue
            if contains_placeholder(value):
                continue
            parent = parents[line_index]

            if parent == "usedefs":
                if value not in workspace_index.all_def_names:
                    errors.append(
                        _yaml_error(
                            code=MessageCode.CROSS_DOC_UNDEFINED_DEF,
                            line_number=line_index + 1,
                            file_name=input_file or str(current_path),
                            name=value,
                        )
                    )
                continue

            if parent in _EVENT_REFERENCE_KEYS:
                if (
                    not _contains_mako_syntax(value)
                    and not _is_url_action(value)
                    and value not in workspace_index.all_event_names
                ):
                    errors.append(
                        _yaml_error(
                            code=MessageCode.CROSS_DOC_UNDEFINED_EVENT,
                            line_number=line_index + 1,
                            file_name=input_file or str(current_path),
                            name=value,
                        )
                    )
                continue

            if parent in _PYTHON_MODULE_REFERENCE_KEYS:
                if own_package is not None:
                    mname = normalize_module_name(value, current_path)
                    if (
                        mname is not None
                        and not mname.startswith(f"{own_package}.")
                        and mname != own_package
                    ):
                        continue
                if _module_path(value) is None:
                    errors.append(
                        _yaml_error(
                            code=MessageCode.CROSS_DOC_MISSING_FILE,
                            line_number=line_index + 1,
                            file_name=input_file or str(current_path),
                            path=value,
                        )
                    )
                continue

            if (
                parent in _FILE_REFERENCE_LIST_PARENTS
                or parent in _ATTACHMENT_FILE_KEYS
            ):
                if parent == "translations":
                    continue
                resolved = (current_path.parent / value).resolve()
                if (
                    not resolved.exists()
                    and parent in _ATTACHMENT_FILE_KEYS
                    and templates_dir is not None
                ):
                    resolved = (templates_dir / value).resolve()
                if not resolved.exists():
                    code = (
                        MessageCode.CROSS_DOC_MISSING_TEMPLATE
                        if parent in _ATTACHMENT_FILE_KEYS
                        else MessageCode.CROSS_DOC_MISSING_FILE
                    )
                    errors.append(
                        _yaml_error(
                            code=code,
                            line_number=line_index + 1,
                            file_name=input_file or str(current_path),
                            path=value,
                        )
                    )
                continue

    for region in _iter_block_scalar_regions(full_content):
        if region.key_name not in _PYTHON_BLOCK_KEYS:
            continue
        for occurrence in _event_helper_occurrences(region.text):
            if occurrence.name not in workspace_index.all_event_names:
                errors.append(
                    _yaml_error(
                        code=MessageCode.CROSS_DOC_UNDEFINED_EVENT,
                        line_number=region.content_start_line + occurrence.line + 1,
                        file_name=input_file or str(current_path),
                        name=occurrence.name,
                    )
                )

    for mako_region in _iter_mako_block_regions(full_content):
        if mako_region.is_expression:
            continue
        for occurrence in _event_helper_occurrences(mako_region.code_text):
            if occurrence.name not in workspace_index.all_event_names:
                content_before = full_content[: mako_region.content_start_offset]
                base_line = content_before.count("\n")
                errors.append(
                    _yaml_error(
                        code=MessageCode.CROSS_DOC_UNDEFINED_EVENT,
                        line_number=base_line + occurrence.line + 1,
                        file_name=input_file or str(current_path),
                        name=occurrence.name,
                    )
                )

    return errors


def _jinja_issue_errors(
    issues: Iterable[JinjaIssue], input_file: str
) -> list[YAMLError]:
    return [
        _yaml_error(
            code=issue.code,
            line_number=issue.line_number,
            file_name=input_file,
            err_str=issue.message,
        )
        for issue in issues
    ]


_UNRESOLVED_DOCUMENT_SEPARATOR_RE = re.compile(
    f"({DOCUMENT_MATCH.pattern})", flags=DOCUMENT_MATCH.flags
)


def _blank_unresolved_include_documents(rendered_body: str) -> str:
    """Blank YAML documents that contain an unresolved Jinja include.

    Rendering an unresolved include leaves a sentinel in its place. The
    original document can no longer be trusted, so blank it while preserving
    line numbers and let the remaining documents validate normally. Document
    separators are re-emitted exactly as rendered instead of being normalised.
    """
    # Splitting on a capturing group keeps each separator so it can be
    # re-emitted verbatim; even indices are document bodies.
    parts = _UNRESOLVED_DOCUMENT_SEPARATOR_RE.split(rendered_body)
    for index in range(0, len(parts), 2):
        if contains_unresolved_include(parts[index]):
            parts[index] = "\n" * parts[index].count("\n")
    return "".join(parts)


def find_errors_from_string(
    full_content: str,
    input_file: str | None = None,
    runtime_options: RuntimeOptions | None = None,
    _jinja_affected_sections: frozenset[int] | None = None,
    workspace_index: WorkspaceIndex | None = None,
    _source_line_map: Mapping[int, int] | None = None,
) -> list[YAMLError]:
    """Return list of YAMLError found in the given full_content string.

    Args:
        full_content: Full YAML content as a string.
        _jinja_affected_sections: Internal — set of YAML document section
            indices (0-based) whose original source contained Jinja2 syntax.
            Type validators are skipped for those sections because rendered
            types may not reflect runtime values. Passed through from the
            ``# use jinja`` preprocessing branch.
        _source_line_map: Internal — rendered-body line to source line map for
            the ``# use jinja`` preprocessing branch. Findings that quote a
            second line in their message (for example ``W609`` naming the
            first use of an id) use it so the message agrees with the mapped
            diagnostic anchor.

    Returns:
        list[YAMLError]: List of YAMLError instances found in the content.
    """
    all_errors: list[YAMLError] = []
    runtime_options = runtime_options or RuntimeOptions()

    if not input_file:
        input_file = "<string input>"

    if has_jinja_header(full_content):
        render_result = preprocess_jinja(full_content, input_file=input_file)
        if render_result.errors:
            return _jinja_issue_errors(render_result.errors, input_file)
        _, _sep, original_body = full_content.partition("\n")
        _, _sep, rendered_body = render_result.text.partition("\n")
        original_sections = DOCUMENT_MATCH.split(original_body)
        jinja_affected: set[int] = set()
        for idx, section in enumerate(original_sections):
            if contains_jinja_syntax(section):
                jinja_affected.add(idx + 1)
        rendered_line_map = _map_rendered_lines_to_source_lines(
            original_body,
            rendered_body,
            source_start_line=2,
        )
        errors = find_errors_from_string(
            _blank_unresolved_include_documents(rendered_body),
            input_file=input_file,
            runtime_options=runtime_options,
            workspace_index=workspace_index,
            _jinja_affected_sections=frozenset(jinja_affected),
            _source_line_map=rendered_line_map,
        )
        for err in errors:
            if err.code == MessageCode.YAML_PARSE_ERROR:
                problem_line = _extract_yaml_parse_problem_line(err.err_str)
                if problem_line is not None:
                    mapped_problem_line = _source_line_for(
                        problem_line, rendered_line_map
                    )
                    err.line_number = mapped_problem_line
                    err.err_str = _rewrite_yaml_parse_error_lines(
                        err.err_str,
                        old_line=problem_line,
                        new_line=mapped_problem_line,
                    )
                    continue
            err.line_number = _source_line_for(err.line_number, rendered_line_map)
        errors.extend(_jinja_issue_errors(render_result.warnings, input_file))
        return [error for error in errors if runtime_options.allows_code(error.code)]

    exclusive_keys = [
        key for key in types_of_blocks if types_of_blocks[key].get("exclusive", True)
    ]
    yaml_parser = _make_yaml_parser()
    prior_conditional_fields: list[dict[str, Any]] = []
    line_number = 1
    section_index = 0
    seen_block_ids: dict[str, int] = {}
    seen_defs: dict[str, list[str]] = {}
    current_doc_path = path_from_uri_or_path(input_file) if input_file else None
    visited_def_includes: set[Path] = (
        {current_doc_path.resolve()} if current_doc_path is not None else set()
    )
    workspace_def_sources: Mapping[Path, str] = (
        workspace_index.as_source_dict() if workspace_index is not None else {}
    )
    workspace_def_roots: list[Path] = (
        list(workspace_index.search_roots) if workspace_index is not None else []
    )

    file_wide_tagged_pdf = _detect_file_wide_tagged_pdf(full_content)
    accessibility_opts = dataclasses.replace(
        runtime_options.accessibility_options(),
        file_wide_tagged_pdf_enabled=file_wide_tagged_pdf,
    )
    for source_code in DOCUMENT_MATCH.split(full_content):
        section_index += 1
        lines_in_code = sum(source_line == "\n" for source_line in source_code)
        source_code = normalize_yaml_document_for_parser(source_code)
        try:
            doc = _with_line_metadata(yaml_parser.load(source_code))
        except (DuplicateKeyError, MarkedYAMLError) as errMess:
            if isinstance(errMess, DuplicateKeyError):
                key_match = re.match(
                    r'found duplicate key "([^"]+)"', errMess.problem or ""
                )
                key_name = key_match.group(1) if key_match else "unknown"
                dup_line = line_number
                if errMess.problem_mark is not None:
                    dup_line = line_number + errMess.problem_mark.line
                all_errors.append(
                    _yaml_error(
                        code=MessageCode.YAML_DUPLICATE_KEY,
                        line_number=dup_line,
                        file_name=input_file,
                        key_name=key_name,
                    )
                )
            elif isinstance(errMess, MarkedYAMLError):
                if errMess.context_mark is not None:
                    errMess.context_mark.line += line_number - 1
                if errMess.problem_mark is not None:
                    errMess.problem_mark.line += line_number - 1
                local_problem_line = 1
                if errMess.context_mark is not None:
                    local_problem_line = errMess.context_mark.line - line_number + 2
                elif errMess.problem_mark is not None:
                    local_problem_line = errMess.problem_mark.line - line_number + 2
                problem_line = line_number
                if errMess.context_mark is not None:
                    problem_line = errMess.context_mark.line + 1
                elif errMess.problem_mark is not None:
                    problem_line = errMess.problem_mark.line + 1
                err_str = _format_missing_jinja_header_error(
                    source_code, line_number=local_problem_line
                )
                if err_str is None:
                    err_str = _format_yaml_parse_error(errMess)
                all_errors.append(
                    _yaml_error(
                        code=MessageCode.YAML_PARSE_ERROR,
                        line_number=problem_line,
                        file_name=input_file,
                        err_str=err_str,
                    )
                )
            else:
                all_errors.append(
                    _yaml_error(
                        code=MessageCode.YAML_PARSE_ERROR,
                        line_number=line_number,
                        file_name=input_file,
                        error=str(errMess),
                    )
                )
            line_number += lines_in_code
            continue

        if doc is None:
            line_number += lines_in_code
            continue
        if not isinstance(doc, dict):
            line_number += lines_in_code
            continue

        accessibility_findings = find_accessibility_findings(
            doc=doc,
            source_code=source_code,
            document_start_line=line_number,
            input_file=input_file,
            options=accessibility_opts,
        )
        for finding in accessibility_findings:
            all_errors.append(
                YAMLError(
                    err_str=finding.message,
                    line_number=finding.line_number,
                    file_name=input_file,
                    code=finding.code,
                )
            )

        doc_keys_lower = _lowercase_key_map(doc)
        non_meta_keys_lower = {
            key.lower()
            for key in doc
            if isinstance(key, str) and not _is_internal_metadata_key(key)
        }
        if non_meta_keys_lower == {"comment"}:
            pass
        else:
            any_types = [
                block
                for block in types_of_blocks
                if block in doc_keys_lower and block != "comment"
            ]
            if len(any_types) == 0:
                all_errors.append(
                    _yaml_error(
                        code=MessageCode.NO_POSSIBLE_TYPES,
                        line_number=line_number,
                        file_name=input_file,
                        document=doc,
                    )
                )
        posb_types = [block for block in exclusive_keys if block in doc_keys_lower]
        if len(posb_types) > 1:
            if len(posb_types) == 2 and posb_types[1] in (
                types_of_blocks[posb_types[0]].get("partners") or []
            ):
                pass
            else:
                all_errors.append(
                    _yaml_error(
                        code=MessageCode.TOO_MANY_TYPES,
                        line_number=line_number,
                        file_name=input_file,
                        possible_types=posb_types,
                    )
                )

        allowed_top_level_keys = _allowed_top_level_keys(doc_keys_lower)
        # Keep the raw key next to its display name so the finding can be
        # anchored to the first unknown key's line instead of the document
        # start. Non-string keys carry no source position (None).
        weird_key_entries: list[tuple[str, str | None]] = []
        for attr in doc:
            if _is_internal_metadata_key(attr):
                continue
            if not isinstance(attr, str):
                weird_key_entries.append((str(attr), None))
            elif attr.lower() not in allowed_top_level_keys:
                weird_key_entries.append((attr, attr))
        if len(weird_key_entries) > 0:
            all_errors.append(
                _yaml_error(
                    code=MessageCode.UNKNOWN_KEYS,
                    line_number=_absolute_document_line(
                        line_number,
                        _relative_unknown_key_line(
                            doc, weird_key_entries[0][1], source_code=source_code
                        ),
                    ),
                    file_name=input_file,
                    keys=[display_key for display_key, _ in weird_key_entries],
                )
            )
        if "on change" in doc_keys_lower and len(non_meta_keys_lower) > 1:
            all_errors.append(
                _yaml_error(
                    code=MessageCode.ON_CHANGE_EXTRA_KEYS,
                    line_number=_absolute_document_line(
                        line_number, _lc_key_line(doc, doc_keys_lower["on change"])
                    ),
                    file_name=input_file,
                )
            )
        if "require" in doc_keys_lower:
            require_key = doc_keys_lower["require"]
            require_value = doc.get(require_key)
            if isinstance(require_value, list):
                if "orelse" not in doc_keys_lower:
                    all_errors.append(
                        _yaml_error(
                            code=MessageCode.REQUIRE_ORELSE_MISSING,
                            line_number=_absolute_document_line(
                                line_number, _lc_key_line(doc, require_key)
                            ),
                            file_name=input_file,
                        )
                    )
                else:
                    orelse_key = doc_keys_lower["orelse"]
                    if not isinstance(doc.get(orelse_key), Mapping):
                        all_errors.append(
                            _yaml_error(
                                code=MessageCode.REQUIRE_ORELSE_TYPE,
                                line_number=_absolute_document_line(
                                    line_number, _lc_key_line(doc, orelse_key)
                                ),
                                file_name=input_file,
                            )
                        )
        id_key = doc_keys_lower.get("id")
        id_text = usable_id(doc.get(id_key)) if id_key is not None else None
        if id_text is not None:
            id_line = _absolute_document_line(line_number, _lc_key_line(doc, id_key))
            first_use = seen_block_ids.get(id_text)
            if first_use is None:
                seen_block_ids[id_text] = id_line
            else:
                all_errors.append(
                    _yaml_error(
                        code=MessageCode.DUPLICATE_BLOCK_ID,
                        line_number=id_line,
                        file_name=input_file,
                        id=id_text,
                        first_line=_source_line_for(first_use, _source_line_map),
                    )
                )
        question_key = doc_keys_lower.get("question")
        if question_key is not None:
            id_value = _get_case_insensitive(doc, "id")
            question_value = doc.get(question_key)
            if not has_usable_id(id_value) and has_usable_question_text(question_value):
                all_errors.append(
                    _yaml_error(
                        code=MessageCode.MISSING_QUESTION_ID,
                        line_number=_absolute_document_line(
                            line_number, _lc_key_line(doc, question_key)
                        ),
                        file_name=input_file,
                        snippet=shorten_question_text(question_value),
                    )
                )
        all_errors.extend(
            validate_table_block_in_doc(doc, doc_keys_lower, line_number, input_file)
        )

        if "include" in doc_keys_lower and workspace_def_sources:
            _collect_defs_from_include_value(
                doc.get(doc_keys_lower["include"]),
                base_path=current_doc_path,
                workspace_sources=workspace_def_sources,
                search_roots=workspace_def_roots,
                seen_defs=seen_defs,
                visited_paths=visited_def_includes,
            )

        has_def = "def" in doc_keys_lower
        has_mako = "mako" in doc_keys_lower
        if has_def and has_mako:
            _record_def_mako(
                doc.get(doc_keys_lower["def"]),
                doc.get(doc_keys_lower["mako"]),
                seen_defs,
            )
        if (has_def or has_mako) and not (has_def and has_mako):
            present_key = "def" if has_def else "mako"
            missing_key = "mako" if has_def else "def"
            all_errors.append(
                _yaml_error(
                    code=MessageCode.DEF_MAKO_REQUIRED,
                    line_number=_absolute_document_line(
                        line_number, _lc_key_line(doc, doc_keys_lower[present_key])
                    ),
                    file_name=input_file,
                    missing_key=missing_key,
                )
            )

        from docassemble_lsp.core.validation.data import validate_data_block

        all_errors.extend(
            validate_data_block(doc_keys_lower, doc, line_number, input_file)
        )

        from docassemble_lsp.core.validation.list_collect import (
            validate_list_collect_mako_labels,
        )

        all_errors.extend(
            validate_list_collect_mako_labels(
                doc_keys_lower, doc, line_number, input_file
            )
        )

        _run_type_validators = (
            _jinja_affected_sections is None
            or section_index not in _jinja_affected_sections
        )
        if _run_type_validators:
            usedefs_prefix = ""
            usedefs_key = doc_keys_lower.get("usedefs")
            if usedefs_key is not None:
                usedefs_val = doc.get(usedefs_key)
                usedef_names = (
                    usedefs_val if isinstance(usedefs_val, list) else [usedefs_val]
                )
                resolved_def_chunks: list[str] = []
                for name in usedef_names:
                    if isinstance(name, str) and name in seen_defs:
                        resolved_def_chunks.extend(seen_defs[name])
                if resolved_def_chunks:
                    usedefs_prefix = "\n".join(resolved_def_chunks) + "\n"
            for key in doc:
                if not isinstance(key, str) or _is_internal_metadata_key(key):
                    continue
                lower_key = key.lower()
                # Docassemble lowercases block keys into a dict so the last
                # casing variant wins when duplicate spellings appear.
                if doc_keys_lower.get(lower_key) != key:
                    continue
                if lower_key in big_dict and "type" in big_dict[lower_key]:
                    if lower_key == "fields":
                        test = big_dict[lower_key]["type"](
                            doc[key], runtime_options=runtime_options
                        )
                    elif lower_key == "submit":
                        test = big_dict[lower_key]["type"](
                            doc[key], prefix=usedefs_prefix
                        )
                    else:
                        test = big_dict[lower_key]["type"](doc[key])
                    for err in test.errors:
                        err_msg, err_line, err_code = _normalize_validator_error(err)
                        mapped_line = _absolute_document_line(
                            line_number,
                            _relative_top_level_error_line(
                                doc, key, err_line, err_code, source_code=source_code
                            ),
                        )
                        all_errors.append(
                            _yaml_error(
                                code=err_code,
                                err_str=err_msg,
                                line_number=mapped_line,
                                file_name=input_file,
                            )
                        )

        unmatched_refs = _find_unmatched_interview_order_references(
            doc, prior_conditional_fields
        )
        for field_var, ref_line in unmatched_refs:
            all_errors.append(
                _yaml_error(
                    code=MessageCode.INTERVIEW_ORDER_UNMATCHED_GUARD,
                    line_number=_absolute_document_line(
                        line_number, _relative_value_line(doc, "code", ref_line)
                    ),
                    file_name=input_file,
                    field_var=field_var,
                )
            )

        if _run_type_validators:
            from docassemble_lsp.core.validation.validation_code_safety import (
                find_unguarded_offscreen_reads,
            )

            for variable, ref_line in find_unguarded_offscreen_reads(
                doc,
                workspace_defined_names=(
                    workspace_index.all_interview_defined_names
                    if workspace_index is not None
                    else frozenset()
                ),
            ):
                all_errors.append(
                    _yaml_error(
                        code=MessageCode.VALIDATION_CODE_OFFSCREEN_READ,
                        line_number=_absolute_document_line(
                            line_number,
                            _relative_value_line(doc, "validation code", ref_line),
                        ),
                        file_name=input_file,
                        variable=variable,
                    )
                )

        from docassemble_lsp.core.validation.visibility import validate_nesting_depth

        all_errors.extend(validate_nesting_depth(doc, line_number, input_file))

        from docassemble_lsp.core.validation.visibility import (
            collect_conditional_fields,
        )

        prior_conditional_fields.extend(collect_conditional_fields(doc, line_number))

        line_number += lines_in_code

    if workspace_index is not None and input_file not in ("<memory>", "<string input>"):
        current_path = path_from_uri_or_path(input_file)
        if current_path and current_path.suffix in (".yml", ".yaml"):
            all_errors.extend(
                _validate_cross_document(
                    full_content, current_path, input_file, workspace_index
                )
            )

    return [error for error in all_errors if runtime_options.allows_code(error.code)]


def find_errors(
    input_file: str,
    runtime_options: RuntimeOptions | None = None,
    workspace_index: WorkspaceIndex | None = None,
) -> list[YAMLError]:
    """Return list of YAMLError found in the given input_file."""
    with open(input_file, "r", encoding="utf-8") as f:
        full_content = f.read()

    return find_errors_from_string(
        full_content,
        input_file=input_file,
        runtime_options=runtime_options,
        workspace_index=workspace_index,
    )
