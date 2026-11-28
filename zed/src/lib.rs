use std::collections::HashMap;
use zed_extension_api::{self as zed, serde_json, settings::LspSettings, LanguageServerId, Result};

const SERVER_ID: &str = "docassemble-lsp";
const DEFAULT_BINARY: &str = "docassemble-lsp";
const DEFAULT_ARG: &str = "lsp";

struct DocassembleExtension;

#[derive(Debug, PartialEq, Eq)]
struct ResolvedCommand {
    command: String,
    args: Vec<String>,
    env: Vec<(String, String)>,
}

fn merge_env(
    base_env: Vec<(String, String)>,
    overrides: Option<&HashMap<String, String>>,
) -> Vec<(String, String)> {
    let mut env = base_env;
    let Some(overrides) = overrides else {
        return env;
    };

    let mut keys: Vec<&String> = overrides.keys().collect();
    keys.sort();
    for key in keys {
        let value = &overrides[key];
        if let Some((_, existing)) = env.iter_mut().find(|(k, _)| k == key) {
            *existing = value.clone();
        } else {
            env.push((key.clone(), value.clone()));
        }
    }
    env
}

fn resolve_command(
    configured_path: Option<String>,
    configured_args: Option<Vec<String>>,
    configured_env: Option<&HashMap<String, String>>,
    detected_path: Option<String>,
    shell_env: Vec<(String, String)>,
) -> Result<ResolvedCommand> {
    let command = match configured_path.filter(|path| !path.trim().is_empty()) {
        Some(path) => path,
        None => detected_path.ok_or_else(|| {
            format!(
                "{DEFAULT_BINARY} was not found on PATH. Install it with `uv tool install docassemble-lsp` (or `pipx install docassemble-lsp`), or configure `lsp.{SERVER_ID}.binary.path` in Zed settings."
            )
        })?,
    };

    let args = configured_args.unwrap_or_else(|| vec![DEFAULT_ARG.to_string()]);
    let env = merge_env(shell_env, configured_env);

    Ok(ResolvedCommand { command, args, env })
}

impl zed::Extension for DocassembleExtension {
    fn new() -> Self {
        Self
    }

    fn language_server_command(
        &mut self,
        language_server_id: &LanguageServerId,
        worktree: &zed::Worktree,
    ) -> Result<zed::Command> {
        if language_server_id.as_ref() != SERVER_ID {
            return Err(format!(
                "unsupported language server id: {}",
                language_server_id.as_ref()
            ));
        }

        let lsp_settings = LspSettings::for_worktree(language_server_id.as_ref(), worktree).ok();
        let binary = lsp_settings
            .as_ref()
            .and_then(|settings| settings.binary.as_ref());

        let configured_path = binary.and_then(|b| b.path.clone());
        let configured_args = binary.and_then(|b| b.arguments.clone());
        let configured_env = binary.and_then(|b| b.env.as_ref());
        let detected_path = if configured_path
            .as_deref()
            .map(str::trim)
            .is_some_and(|path| !path.is_empty())
        {
            None
        } else {
            worktree.which(DEFAULT_BINARY)
        };

        let resolved = resolve_command(
            configured_path,
            configured_args,
            configured_env,
            detected_path,
            worktree.shell_env(),
        )?;

        Ok(zed::Command {
            command: resolved.command,
            args: resolved.args,
            env: resolved.env,
        })
    }

    fn language_server_initialization_options(
        &mut self,
        language_server_id: &LanguageServerId,
        worktree: &zed::Worktree,
    ) -> Result<Option<serde_json::Value>> {
        let options = LspSettings::for_worktree(language_server_id.as_ref(), worktree)
            .ok()
            .and_then(|settings| settings.initialization_options);
        Ok(options)
    }

    fn language_server_workspace_configuration(
        &mut self,
        language_server_id: &LanguageServerId,
        worktree: &zed::Worktree,
    ) -> Result<Option<serde_json::Value>> {
        let settings = LspSettings::for_worktree(language_server_id.as_ref(), worktree)
            .ok()
            .and_then(|settings| settings.settings);
        Ok(settings)
    }
}

zed::register_extension!(DocassembleExtension);

#[cfg(test)]
mod tests {
    use super::*;
    use globset::{Glob, GlobSetBuilder};
    use serde::Deserialize;
    use std::path::PathBuf;

    const RECOMMENDED_FILE_TYPE_GLOBS: &[&str] =
        &["**/data/questions/**/*.yml", "**/data/questions/**/*.yaml"];

    #[derive(Debug, Deserialize)]
    struct DetectionCase {
        path: String,
        zed: bool,
    }

    #[test]
    fn resolves_default_binary_from_path() {
        let resolved = resolve_command(
            None,
            None,
            None,
            Some("/usr/local/bin/docassemble-lsp".to_string()),
            vec![("PATH".to_string(), "/usr/local/bin".to_string())],
        )
        .expect("should resolve detected binary");

        assert_eq!(
            resolved,
            ResolvedCommand {
                command: "/usr/local/bin/docassemble-lsp".to_string(),
                args: vec!["lsp".to_string()],
                env: vec![("PATH".to_string(), "/usr/local/bin".to_string())],
            }
        );
    }

    #[test]
    fn prefers_configured_binary_arguments_and_merges_env() {
        let mut env_overrides = HashMap::new();
        env_overrides.insert("DOCASSEMBLE_LSP_LOG_LEVEL".to_string(), "DEBUG".to_string());
        env_overrides.insert("PATH".to_string(), "/custom/bin".to_string());

        let resolved = resolve_command(
            Some("mise".to_string()),
            Some(vec![
                "run".to_string(),
                "--cd".to_string(),
                "/repo".to_string(),
                "//lsp:lsp".to_string(),
            ]),
            Some(&env_overrides),
            Some("/ignored/docassemble-lsp".to_string()),
            vec![
                ("PATH".to_string(), "/usr/bin".to_string()),
                ("HOME".to_string(), "/Users/test".to_string()),
            ],
        )
        .expect("should resolve configured binary");

        assert_eq!(resolved.command, "mise");
        assert_eq!(resolved.args, vec!["run", "--cd", "/repo", "//lsp:lsp"]);
        assert_eq!(
            resolved.env,
            vec![
                ("PATH".to_string(), "/custom/bin".to_string()),
                ("HOME".to_string(), "/Users/test".to_string()),
                ("DOCASSEMBLE_LSP_LOG_LEVEL".to_string(), "DEBUG".to_string()),
            ]
        );
    }

    #[test]
    fn treats_blank_configured_path_as_unset() {
        let resolved = resolve_command(
            Some("   ".to_string()),
            None,
            None,
            Some("/opt/bin/docassemble-lsp".to_string()),
            vec![],
        )
        .expect("blank path should fall back to PATH lookup");

        assert_eq!(resolved.command, "/opt/bin/docassemble-lsp");
    }

    #[test]
    fn reports_actionable_error_when_binary_is_missing() {
        let err = resolve_command(None, None, None, None, vec![])
            .expect_err("missing binary should fail");
        assert!(err.contains("uv tool install docassemble-lsp"));
        assert!(err.contains("lsp.docassemble-lsp.binary.path"));
    }

    #[test]
    fn recommended_file_types_globs_match_shared_detection_corpus() {
        // Mirrors Zed's `globset::Glob::new` compilation in
        // `crates/language/src/language_settings.rs` and Windows backslash
        // normalization in `crates/language/src/language_registry.rs`.
        let mut builder = GlobSetBuilder::new();
        for pattern in RECOMMENDED_FILE_TYPE_GLOBS {
            builder.add(Glob::new(pattern).expect("valid glob"));
        }
        let matcher = builder.build().expect("valid globset");

        let corpus_path = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("..")
            .join("fixtures/detection/paths.json");
        let raw = std::fs::read_to_string(&corpus_path).expect("read shared detection corpus");
        let cases: Vec<DetectionCase> = serde_json::from_str(&raw).expect("parse paths.json");
        assert!(!cases.is_empty());

        for case in cases {
            let normalized = case.path.replace('\\', "/");
            let actual = matcher.is_match(&normalized);
            assert_eq!(
                actual, case.zed,
                "mismatch for path {:?} (normalized {:?})",
                case.path, normalized
            );
        }
    }
}
