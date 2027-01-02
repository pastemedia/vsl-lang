//! VSL Video IR (VIR) JSON compiler crate (Rust core) backed by real AST parsing and exact rational timing.

use vsl_syntax::{parse_source, BlockNode};
use vsl_types::Rational;

#[derive(Debug, Clone)]
pub struct SceneSummary {
    pub id: String,
    pub name: String,
    pub start: Rational,
    pub duration: Rational,
    pub end: Rational,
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
    pub duration: Rational,
    pub duration_seconds: f64,
    pub frame_count: u64,
    pub scene_count: usize,
    pub node_count: usize,
    pub track_count: usize,
    pub scenes: Vec<SceneSummary>,
}

fn parse_px(raw: &str) -> Option<i64> {
    let trimmed = raw.strip_suffix("px")?;
    trimmed.parse::<f64>().ok().map(|v| v.round() as i64)
}

fn parse_rational_time(raw: &str, fps: Rational) -> Option<Rational> {
    if let Some(s) = raw.strip_suffix("ms") {
        let val = Rational::parse_decimal(s)?;
        Rational::from_i128(val.num as i128, (val.den as i128).checked_mul(1000)?)
    } else if let Some(s) = raw.strip_suffix('s') {
        Rational::parse_decimal(s)
    } else if let Some(s) = raw.strip_suffix('f') {
        let val = Rational::parse_decimal(s)?;
        let n = (val.num as i128).checked_mul(fps.den as i128)?;
        let d = (val.den as i128).checked_mul(fps.num as i128)?;
        Rational::from_i128(n, d)
    } else {
        Rational::parse_decimal(raw)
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
                if let Some(r) = Rational::checked_new(n, d) {
                    if r.num > 0 {
                        return r;
                    }
                }
            }
        }
    }
    if let Some(r) = Rational::parse_decimal(first) {
        if r.num > 0 {
            return r;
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
    if !matches!(vsl_version.as_str(), "0.1" | "0.2" | "0.3") {
        return Err(format!("Unsupported @version '{}'", vsl_version));
    }

    let mut width = 1920i64;
    let mut height = 1080i64;
    let mut fps = Rational::new(30, 1);
    let mut duration = Rational::new(0, 1);

    for decl in &video.declarations {
        match decl.name.as_str() {
            "size" if decl.values.len() >= 2 => {
                let w = parse_px(&decl.values[0]).ok_or_else(|| "Video size width must be in px".to_string())?;
                let h = parse_px(&decl.values[1]).ok_or_else(|| "Video size height must be in px".to_string())?;
                if w <= 0 || h <= 0 {
                    return Err(format!("Video dimensions must be positive, got {}x{}", w, h));
                }
                width = w;
                height = h;
            }
            "fps" => {
                fps = parse_fps_values(&decl.values);
            }
            _ => {}
        }
    }
    for decl in &video.declarations {
        if decl.name == "duration" && !decl.values.is_empty() {
            if let Some(d) = parse_rational_time(&decl.values[0], fps) {
                duration = d;
            }
        }
    }

    let mut scenes = Vec::new();
    for child in &video.children {
        if child.kind != "scene" {
            continue;
        }
        let mut s_start = Rational::new(0, 1);
        let mut s_dur = Rational::new(0, 1);
        for d in &child.declarations {
            if d.name == "start" && !d.values.is_empty() {
                if let Some(v) = parse_rational_time(&d.values[0], fps) {
                    s_start = v;
                }
            }
            if d.name == "duration" && !d.values.is_empty() {
                if let Some(v) = parse_rational_time(&d.values[0], fps) {
                    s_dur = v;
                }
            }
        }
        let s_end = s_start.checked_add(s_dur).unwrap_or(s_start);
        scenes.push(SceneSummary {
            id: format!("{}/{}", video.name, child.name),
            name: child.name.clone(),
            start: s_start,
            duration: s_dur,
            end: s_end,
            start_seconds: s_start.as_f64(),
            duration_seconds: s_dur.as_f64(),
            node_count: child.children.iter().map(count_nodes).sum(),
            track_count: count_tracks(child),
        });
    }

    let scene_count = scenes.len();
    let node_count = count_nodes(video);
    let track_count = count_tracks(video);
    let frame_count = Rational::frame_count(duration, fps);

    Ok(VirSummary {
        vsl_version,
        project_id: video.name.clone(),
        width,
        height,
        fps,
        duration,
        duration_seconds: duration.as_f64(),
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

fn rat_json(r: Rational) -> String {
    format!("{{\"num\":{},\"den\":{},\"seconds\":{:.6}}}", r.num, r.den, r.as_f64())
}

pub fn to_vir_json(summary: &VirSummary) -> String {
    let scenes_json: Vec<String> = summary
        .scenes
        .iter()
        .map(|s| {
            format!(
                "{{\"id\":\"{}\",\"name\":\"{}\",\"start\":{},\"duration\":{},\"end\":{},\"startSeconds\":{:.6},\"durationSeconds\":{:.6},\"nodeCount\":{},\"trackCount\":{}}}",
                escape_json(&s.id),
                escape_json(&s.name),
                rat_json(s.start),
                rat_json(s.duration),
                rat_json(s.end),
                s.start_seconds,
                s.duration_seconds,
                s.node_count,
                s.track_count
            )
        })
        .collect();
    format!(
        "{{\"virVersion\":\"0.1\",\"vslVersion\":\"{}\",\"project\":{{\"id\":\"{}\",\"width\":{},\"height\":{},\"fps\":{{\"num\":{},\"den\":{}}},\"duration\":{},\"durationSeconds\":{:.6},\"frameCount\":{},\"sceneCount\":{},\"nodeCount\":{},\"trackCount\":{}}},\"scenes\":[{}]}}",
        escape_json(&summary.vsl_version),
        escape_json(&summary.project_id),
        summary.width,
        summary.height,
        summary.fps.num,
        summary.fps.den,
        rat_json(summary.duration),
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
        assert_eq!(sum.scenes[1].start, Rational::new(2, 1));
        let json = to_vir_json(&sum);
        assert!(json.contains("\"sceneCount\":2"));
        assert!(json.contains("\"duration\":{\"num\":5,\"den\":1"));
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
            duration: Rational::new(1, 1),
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
