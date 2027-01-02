"""Built-in reusable VSL project templates and cinematic presets."""

from __future__ import annotations

from typing import Dict, List


TEMPLATES: Dict[str, str] = {
    "vertical-promo": """@version 0.1;

video promo {
  size: 1080px 1920px;
  fps: 30;
  duration: 10s;
  seed: 2027;
  background: #11151A;
  working-color: linear-srgb;

  scene opening {
    start: 0s;
    duration: 5s;

    rect accent {
      at: 80px 1340px;
      size: 220px 12px;
      fill: #FFC860;
      radius: 6px;
    }

    text headline {
      content: "OMEGA OFFSET PRINTERS";
      at: 80px 1400px;
      size: 920px 220px;
      font-family: "Inter";
      font-size: 64px;
      font-weight: bold;
      fill: white;
      opacity: 1;
    }

    track headline.opacity {
      key 0s: 0;
      key 1s: 1 ease(out-cubic);
    }
  }

  scene closing {
    start: 5s;
    duration: 5s;

    text endcard {
      content: "Print with confidence.";
      at: 80px 780px;
      size: 920px 280px;
      font-family: "Inter";
      font-size: 78px;
      align: center;
      fill: white;
    }

    track endcard.opacity {
      key 0s: 0;
      key 0.5s: 1;
      key 4.5s: 1;
      key 5s: 0;
    }
  }

  output master {
    format: mp4;
    codec: h264;
    color: rec709;
    audio-rate: 48000Hz;
  }
}
""",
    "title-card": """@version 0.1;

video title_card {
  size: 1920px 1080px;
  fps: 24;
  duration: 4s;
  seed: 2027;
  background: #0D1117;
  working-color: linear-srgb;

  scene main {
    start: 0s;
    duration: 4s;

    rect rule_bar {
      at: 760px 440px;
      size: 400px 6px;
      fill: #58A6FF;
      radius: 3px;
    }

    text title {
      content: "CHAPTER ONE";
      at: 160px 480px;
      size: 1600px 140px;
      font-family: "Inter";
      font-size: 92px;
      font-weight: bold;
      align: center;
      fill: white;
    }

    text subtitle {
      content: "Style the scene. Direct the time.";
      at: 260px 620px;
      size: 1400px 80px;
      font-family: "Inter";
      font-size: 38px;
      align: center;
      fill: #C9D1D9;
    }

    track title.opacity {
      key 0s: 0;
      key 0.8s: 1 ease(out-cubic);
      key 3.4s: 1;
      key 4s: 0 ease(in-cubic);
    }

    track subtitle.opacity {
      key 0s: 0;
      key 0.4s: 0;
      key 1.2s: 1 ease(out-cubic);
      key 3.4s: 1;
      key 4s: 0 ease(in-cubic);
    }
  }
}
""",
    "lower-third": """@version 0.1;

video lower_third {
  size: 1920px 1080px;
  fps: 30;
  duration: 5s;
  seed: 2027;
  background: #000000;
  working-color: linear-srgb;

  scene badge {
    start: 0s;
    duration: 5s;

    rect bg {
      at: 96px 820px;
      size: 620px 132px;
      fill: #161B22;
      radius: 10px;
    }

    rect stripe {
      at: 96px 820px;
      size: 12px 132px;
      fill: #FFC860;
      radius: 6px;
    }

    text speaker {
      content: "Alex Rivera";
      at: 132px 842px;
      size: 550px 56px;
      font-family: "Inter";
      font-size: 40px;
      font-weight: bold;
      fill: white;
    }

    text role {
      content: "Creative Director";
      at: 132px 898px;
      size: 550px 40px;
      font-family: "Inter";
      font-size: 26px;
      fill: #FFC860;
    }

    track bg.opacity {
      key 0s: 0;
      key 0.4s: 0.95 ease(out-cubic);
      key 4.5s: 0.95;
      key 5s: 0 ease(in-cubic);
    }

    track speaker.opacity {
      key 0s: 0;
      key 0.5s: 1 ease(out-cubic);
      key 4.5s: 1;
      key 5s: 0 ease(in-cubic);
    }
  }
}
""",
    "explainer-30s": """@version 0.1;

video explainer30 {
  size: 1920px 1080px;
  fps: 30;
  duration: 30s;
  seed: 2027;
  background: #0F172A;
  working-color: linear-srgb;

  scene intro {
    start: 0s;
    duration: 10s;

    text hook {
      content: "Why Declarative Video Matters";
      at: 160px 440px;
      size: 1600px 180px;
      font-family: "Inter";
      font-size: 76px;
      font-weight: bold;
      align: center;
      fill: white;
    }

    track hook.opacity {
      key 0s: 0;
      key 0.8s: 1 ease(out-cubic);
    }
  }

  scene body {
    start: 10s;
    duration: 12s;

    rect card {
      at: 260px 260px;
      size: 1400px 560px;
      fill: #1E293B;
      radius: 24px;
    }

    text point {
      content: "Deterministic frames. Surgical AI patches.";
      at: 340px 480px;
      size: 1240px 160px;
      font-family: "Inter";
      font-size: 56px;
      align: center;
      fill: #38BDF8;
    }

    track point.opacity {
      key 0s: 0;
      key 0.8s: 1 ease(out-cubic);
    }
  }

  scene outro {
    start: 22s;
    duration: 8s;

    text cta {
      content: "Style the scene. Direct the time. Render the film.";
      at: 160px 460px;
      size: 1600px 180px;
      font-family: "Inter";
      font-size: 58px;
      align: center;
      fill: #FBBF24;
    }

    track cta.opacity {
      key 0s: 0;
      key 0.6s: 1 ease(out-cubic);
      key 7.2s: 1;
      key 8s: 0 ease(in-cubic);
    }
  }
}
""",
}


def list_templates() -> List[str]:
    return sorted(TEMPLATES.keys())


def get_template(name: str) -> str:
    if name not in TEMPLATES:
        raise KeyError(f"Unknown template '{name}'. Available: {', '.join(list_templates())}")
    return TEMPLATES[name]
