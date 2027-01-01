//! Core rational time and unit types for VSL Rust core.

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Rational {
    pub num: i64,
    pub den: i64,
}

impl Rational {
    pub fn new(num: i64, den: i64) -> Self {
        assert!(den > 0, "denominator must be positive");
        let g = gcd(num.abs(), den);
        Self { num: num / g, den: den / g }
    }

    pub fn frame_time(frame_index: u64, fps: Rational) -> Rational {
        Rational::new((frame_index as i64) * fps.den, fps.num)
    }
}

fn gcd(mut a: i64, mut b: i64) -> i64 {
    while b != 0 {
        let t = a % b;
        a = b;
        b = t;
    }
    if a == 0 { 1 } else { a }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ntsc_rational_frame_time() {
        let fps = Rational::new(30000, 1001);
        let t1000 = Rational::frame_time(1000, fps);
        assert_eq!(t1000, Rational::new(1001, 30));
    }
}
