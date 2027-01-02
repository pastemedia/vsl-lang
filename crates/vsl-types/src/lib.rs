//! Core rational time and unit types for VSL Rust core.

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Rational {
    pub num: i64,
    pub den: i64,
}

impl Rational {
    pub fn new(num: i64, den: i64) -> Self {
        Self::checked_new(num, den).expect("denominator must be positive")
    }

    pub fn checked_new(num: i64, den: i64) -> Option<Self> {
        if den <= 0 {
            return None;
        }
        Self::from_i128(num as i128, den as i128)
    }

    pub fn from_i128(num: i128, den: i128) -> Option<Self> {
        if den <= 0 {
            return None;
        }
        let g = gcd_i128(num.abs(), den);
        let rn = i64::try_from(num / g).ok()?;
        let rd = i64::try_from(den / g).ok()?;
        Some(Self { num: rn, den: rd })
    }

    pub fn frame_time(frame_index: u64, fps: Rational) -> Rational {
        Self::checked_frame_time(frame_index, fps).unwrap_or(Rational { num: 0, den: 1 })
    }

    pub fn checked_frame_time(frame_index: u64, fps: Rational) -> Option<Rational> {
        if fps.num <= 0 || fps.den <= 0 {
            return None;
        }
        let n = (frame_index as i128).checked_mul(fps.den as i128)?;
        Self::from_i128(n, fps.num as i128)
    }

    pub fn checked_add(self, other: Rational) -> Option<Rational> {
        let n = (self.num as i128)
            .checked_mul(other.den as i128)?
            .checked_add((other.num as i128).checked_mul(self.den as i128)?)?;
        let d = (self.den as i128).checked_mul(other.den as i128)?;
        Self::from_i128(n, d)
    }

    pub fn frame_count(duration: Rational, fps: Rational) -> u64 {
        if duration.num <= 0 || duration.den <= 0 || fps.num <= 0 || fps.den <= 0 {
            return 0;
        }
        let n = (duration.num as i128).saturating_mul(fps.num as i128);
        let d = (duration.den as i128).saturating_mul(fps.den as i128);
        if d <= 0 {
            return 0;
        }
        let ceil_frames = (n + d - 1) / d;
        u64::try_from(ceil_frames.max(0)).unwrap_or(u64::MAX)
    }

    pub fn parse_decimal(raw: &str) -> Option<Rational> {
        let s = raw.trim();
        if s.is_empty() {
            return None;
        }
        let (neg, body) = if let Some(rest) = s.strip_prefix('-') {
            (true, rest)
        } else {
            (false, s)
        };
        if let Some((int_part, frac_part)) = body.split_once('.') {
            if int_part.is_empty() && frac_part.is_empty() {
                return None;
            }
            if !int_part.chars().all(|c| c.is_ascii_digit()) || !frac_part.chars().all(|c| c.is_ascii_digit()) {
                return None;
            }
            let mut scale: i128 = 1;
            for _ in 0..frac_part.len() {
                scale = scale.checked_mul(10)?;
            }
            let ip: i128 = if int_part.is_empty() { 0 } else { int_part.parse().ok()? };
            let fp: i128 = if frac_part.is_empty() { 0 } else { frac_part.parse().ok()? };
            let total = ip.checked_mul(scale)?.checked_add(fp)?;
            Self::from_i128(if neg { -total } else { total }, scale)
        } else {
            if !body.chars().all(|c| c.is_ascii_digit()) {
                return None;
            }
            let ip: i128 = body.parse().ok()?;
            Self::from_i128(if neg { -ip } else { ip }, 1)
        }
    }

    pub fn as_f64(self) -> f64 {
        (self.num as f64) / (self.den as f64)
    }
}

fn gcd_i128(mut a: i128, mut b: i128) -> i128 {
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
        assert_eq!(Rational::checked_frame_time(10, Rational { num: 0, den: 1 }), None);
        assert_eq!(Rational::parse_decimal("0.5"), Some(Rational::new(1, 2)));
        assert_eq!(Rational::frame_count(Rational::new(10, 1), fps), 300);
    }
}
