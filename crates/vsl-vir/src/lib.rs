//! VSL Video IR (VIR) JSON compiler crate (Rust core) backed by real AST parsing.

use vsl_syntax::{parse_source, BlockNode};
use vsl_types::Rational;

#[derive(Debug, Clone)]
pub struct SceneSummary {
    pub name: String,
    pub start_seconds: f64,
    pub duration_seconds: f64,
    pub node_count: usize,
    pub track_count: usize,
}

#[derive(Debug, Clone)]
pub struct VirSummary {
    pub vsl_version: String,
    pub project_id: String,
    pub width: i64,
    pub height: i64,
    pub fps: Rational,
    pub duration_seconds: f64,
    pub frame_count: u64,
    pub scene_count: usize,
    pub node_count: usize,
    pub track_count: usize,
    pub scenes: Vec<SceneSummary>,
}

fn parse_px(raw: &str) -> Option<i64> {
    let trimmed = raw.strip_suffix("px").unwrap_or(raw);
    trimmed.parse::<f64>().ok().map(|v| v.round() as i64)
}

fn parse_seconds(raw: &str, fps: Rational) -> Option<f64> {
    if let Some(s) = raw.strip_suffix("ms") {
        s.parse::<f64>().ok().map(|v| v / 1000.0)
    } else if let Some(s) = raw.strip_suffix('s') {
        s.parse::<f64>().ok()
    } else if let Some(s) = raw.strip_suffix('f') {
        s.parse::<f64>().ok().map(|v| v * (fps.den as f64) / (fps.num as f64))
    } else {
        raw.parse::<f64>().ok()
    }
}

fn parse_fps_values(vals: &[String]) -> Rational {
    if vals.is_empty() {
        return Rational::new(30, 1);
    }
    let first = &vals[0];
    if let Some(inner) = first.strip_prefix("ratio(").and_then(|s| s.strip_suffix(')')) {
        let parts: Vec<&str> = inner.split(',').map(|p| p.trim()).collect();
        if parts.len() == 2 {
            if let (Ok(n), Ok(d)) = (parts[0].parse::<i64>(), parts[1].parse::<i64>()) {
                if n > 0 && d > 0 {
                    return Rational::new(n, d);
                }
            }
        }
    }
    if let Ok(n) = first.parse::<i64>() {
        if n > 0 {
            return Rational::new(n, 1);
        }
    }
    Rational::new(30, 1)
}

fn count_nodes(node: &BlockNode) -> usize {
    1 + node.children.iter().map(count_nodes).sum::<usize>()
}

fn count_tracks(node: &BlockNode) -> usize {
    node.tracks.len() + node.children.iter().map(count_tracks).sum::<usize>()
}

pub fn compile_summary(source: &str) -> Result<VirSummary, String> {
    let module = parse_source(source)?;
    let video = module
        .nodes
        .iter()
        .find(|n| n.kind == "video")
        .ok_or_else(|| "Missing `video <name> { ... }` block".to_string())?;

    let vsl_version = module.version.unwrap_or_else(|| "0.1".into());
    let mut width = 1920i64;
    let mut height = 1080i64;
    let mut fps = Rational::new(30, 1);
    let mut duration_s = 0.0f64;

    for decl in &video.declarations {
        match decl.name.as_str() {
            "size" if decl.values.len() >= 2 => {
                if let Some(w) = parse_px(&decl.values[0]) { width = w; }
                if let Some(h) = parse_px(&decl.values[1]) { height = h; }
            }
            "fps" => {
                fps = parse_fps_values(&decl.values);
            }
            _ => {}
        }
    }
    for decl in &video.declarations {
        if decl.name == "duration" && !decl.values.is_empty() {
            if let Some(d) = parse_seconds(&decl.values[0], fps) {
                duration_s = d;
            }
        }
    }

    let mut scenes = Vec::new();
    for child in &video.children {
        if child.kind != "scene" {
            continue;
        }
        let mut s_start = 0.0f64;
        let mut s_dur = 0.0f64;
        for d in &child.declarations {
            if d.name == "start" && !d.values.is_empty() {
                if let Some(v) = parse_seconds(&d.values[0], fps) { s_start = v; }
            }
            if d.name == "duration" && !d.values.is_empty() {
                if let Some(v) = parse_seconds(&d.values[0], fps) { s_dur = v; }
            }
        }
        scenes.push(SceneSummary {
            name: child.name.clone(),
            start_seconds: s_start,
            duration_seconds: s_dur,
            node_count: child.children.iter().map(count_nodes).sum(),
            track_count: count_tracks(child),
        });
    }

    let scene_count = scenes.len();
    let node_count = count_nodes(video);
    let track_count = count_tracks(video);
    let frame_count = if duration_s > 0.0 {
        ((duration_s * fps.num as f64) / fps.den as f64).ceil().max(0.0) as u64
    } else {
        0
    };

    Ok(VirSummary {
        vsl_version,
        project_id: video.name.clone(),
        width,
        height,
        fps,
        duration_seconds: duration_s,
        frame_count,
        scene_count,
        node_count,
        track_count,
        scenes,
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
    let scenes_json: Vec<String> = summary
        .scenes
        .iter()
        .map(|s| {
            format!(
                "{{\"name\":\"{}\",\"startSeconds\":{:.6},\"durationSeconds\":{:.6},\"nodeCount\":{},\"trackCount\":{}}}",
                escape_json(&s.name),
                s.start_seconds,
                s.duration_seconds,
                s.node_count,
                s.track_count
            )
        })
        .collect();
    format!(
        "{{\"virVersion\":\"0.1\",\"vslVersion\":\"{}\",\"project\":{{\"id\":\"{}\",\"width\":{},\"height\":{},\"fps\":{{\"num\":{},\"den\":{}}},\"durationSeconds\":{:.6},\"frameCount\":{},\"sceneCount\":{},\"nodeCount\":{},\"trackCount\":{}}},\"scenes\":[{}]}}",
        escape_json(&summary.vsl_version),
        escape_json(&summary.project_id),
        summary.width,
        summary.height,
        summary.fps.num,
        summary.fps.den,
        summary.duration_seconds,
        summary.frame_count,
        summary.scene_count,
        summary.node_count,
        summary.track_count,
        scenes_json.join(",")
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn compiles_basic_promo_to_vir_json() {
        let src = "@version 0.3; video promo { size: 1080px 1920px; fps: 24; duration: 5s; scene opening { start: 0s; duration: 2s; track a.opacity { key 0s: 0; key 1s: 1; } } scene closing { start: 2s; duration: 3s; } }";
        let sum = compile_summary(src).expect("should compile");
        assert_eq!(sum.project_id, "promo");
        assert_eq!(sum.width, 1080);
        assert_eq!(sum.height, 1920);
        assert_eq!(sum.scene_count, 2);
        assert_eq!(sum.track_count, 1);
        assert_eq!(sum.fps.num, 24);
        assert_eq!(sum.frame_count, 120);
        assert_eq!(sum.scenes[0].name, "opening");
        assert_eq!(sum.scenes[1].start_seconds, 2.0);
        let json = to_vir_json(&sum);
        assert!(json.contains("\"sceneCount\":2"));
        assert!(json.contains("\"scenes\":["));
    }

    #[test]
    fn handles_ntsc_ratio_fps_and_ignores_comments() {
        let src = "// scene fake comment\n@version 0.3; video ntsc { fps: ratio(30000, 1001); duration: 10s; scene s1 { start: 0s; duration: 10s; } }";
        let sum = compile_summary(src).expect("should compile");
        assert_eq!(sum.fps.num, 30000);
        assert_eq!(sum.fps.den, 1001);
        assert_eq!(sum.scene_count, 1);
        assert_eq!(sum.frame_count, 300);
    }

    #[test]
    fn escapes_json_special_chars() {
        let sum = VirSummary {
            vsl_version: "0.3".into(),
            project_id: "promo\"\\test\n".into(),
            width: 1920,
            height: 1080,
            fps: Rational::new(30, 1),
            duration_seconds: 1.0,
            frame_count: 30,
            scene_count: 1,
            node_count: 2,
            track_count: 0,
            scenes: vec![],
        };
        let json = to_vir_json(&sum);
        assert!(json.contains("\"promo\\\"\\\\test\\n\""));
    }
}
