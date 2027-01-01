//! VSL Video IR (VIR) JSON compiler crate (Rust core).

use vsl_syntax::{tokenize, TokenKind};
use vsl_types::Rational;

#[derive(Debug, Clone)]
pub struct VirSummary {
    pub vsl_version: String,
    pub project_id: String,
    pub fps: Rational,
    pub scene_count: usize,
}

pub fn compile_summary(source: &str) -> Result<VirSummary, String> {
    let toks = tokenize(source);
    let mut vsl_version = String::from("0.1");
    let mut project_id = String::from("untitled");
    let mut scene_count = 0usize;

    let mut fps = Rational::new(30, 1);
    let mut i = 0;
    while i < toks.len() {
        let t = &toks[i];
        if t.kind == TokenKind::AtIdent && t.text == "@version" && i + 1 < toks.len() {
            vsl_version = toks[i + 1].text.clone();
            i += 2;
            continue;
        }
        if t.kind == TokenKind::Ident && t.text == "video" && i + 1 < toks.len() {
            project_id = toks[i + 1].text.clone();
            i += 2;
            continue;
        }
        if t.kind == TokenKind::Ident && t.text == "fps" && i + 2 < toks.len() && toks[i + 1].text == ":" {
            if let Ok(parsed) = toks[i + 2].text.parse::<i64>() {
                if parsed > 0 {
                    fps = Rational::new(parsed, 1);
                }
            }
            i += 3;
            continue;
        }
        if t.kind == TokenKind::Ident && t.text == "scene" {
            scene_count += 1;
        }
        i += 1;
    }

    if project_id == "untitled" {
        return Err("Missing `video <name> { ... }` block".into());
    }

    Ok(VirSummary {
        vsl_version,
        project_id,
        fps,
        scene_count,
    })
}

fn escape_json(raw: &str) -> String {
    let mut out = String::with_capacity(raw.len());
    for ch in raw.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out
}

pub fn to_vir_json(summary: &VirSummary) -> String {
    format!(
        "{{\"virVersion\":\"0.1\",\"vslVersion\":\"{}\",\"project\":{{\"id\":\"{}\",\"fps\":{{\"num\":{},\"den\":{}}},\"sceneCount\":{}}}}}",
        escape_json(&summary.vsl_version),
        escape_json(&summary.project_id),
        summary.fps.num,
        summary.fps.den,
        summary.scene_count
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn compiles_basic_promo_to_vir_json() {
        let src = "@version 0.1; video promo { fps: 24; scene opening { } scene closing { } }";
        let sum = compile_summary(src).expect("should compile");
        assert_eq!(sum.project_id, "promo");
        assert_eq!(sum.scene_count, 2);
        assert_eq!(sum.fps.num, 24);
        let json = to_vir_json(&sum);
        assert!(json.contains("\"sceneCount\":2"));
        assert!(json.contains("\"num\":24"));
    }

    #[test]
    fn escapes_json_special_chars() {
        let sum = VirSummary {
            vsl_version: "0.3".into(),
            project_id: "promo\"\\test\n".into(),
            fps: Rational::new(30, 1),
            scene_count: 1,
        };
        let json = to_vir_json(&sum);
        assert!(json.contains("\"promo\\\"\\\\test\\n\""));
    }
}
