//! UTF-8 lexer with byte-offset spans for VSL Rust core.

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum TokenKind {
    AtIdent,
    Ident,
    Number,
    StringLit,
    Color,
    LBrace,
    RBrace,
    LParen,
    RParen,
    Colon,
    Semi,
    Comma,
    Dot,
    Eof,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Token {
    pub kind: TokenKind,
    pub text: String,
    pub start: usize,
    pub end: usize,
}

pub fn tokenize(src: &str) -> Vec<Token> {
    let mut out = Vec::new();
    let bytes = src.as_bytes();
    let mut i = 0;
    while i < bytes.len() {
        let b = bytes[i];
        if b.is_ascii_whitespace() {
            i += 1;
            continue;
        }
        let start = i;
        match b {
            b'{' => { i += 1; out.push(Token { kind: TokenKind::LBrace, text: "{".into(), start, end: i }); }
            b'}' => { i += 1; out.push(Token { kind: TokenKind::RBrace, text: "}".into(), start, end: i }); }
            b'(' => { i += 1; out.push(Token { kind: TokenKind::LParen, text: "(".into(), start, end: i }); }
            b')' => { i += 1; out.push(Token { kind: TokenKind::RParen, text: ")".into(), start, end: i }); }
            b':' => { i += 1; out.push(Token { kind: TokenKind::Colon, text: ":".into(), start, end: i }); }
            b';' => { i += 1; out.push(Token { kind: TokenKind::Semi, text: ";".into(), start, end: i }); }
            b',' => { i += 1; out.push(Token { kind: TokenKind::Comma, text: ",".into(), start, end: i }); }
            b'.' => { i += 1; out.push(Token { kind: TokenKind::Dot, text: ".".into(), start, end: i }); }
            b'@' => {
                i += 1;
                while i < bytes.len() && (bytes[i].is_ascii_alphanumeric() || bytes[i] == b'_' || bytes[i] == b'-') { i += 1; }
                out.push(Token { kind: TokenKind::AtIdent, text: src[start..i].into(), start, end: i });
            }
            b'#' => {
                i += 1;
                while i < bytes.len() && bytes[i].is_ascii_hexdigit() { i += 1; }
                out.push(Token { kind: TokenKind::Color, text: src[start..i].into(), start, end: i });
            }
            b'"' => {
                i += 1;
                while i < bytes.len() && bytes[i] != b'"' {
                    if bytes[i] == b'\\' && i + 1 < bytes.len() { i += 2; } else { i += 1; }
                }
                if i < bytes.len() { i += 1; }
                out.push(Token { kind: TokenKind::StringLit, text: src[start..i].into(), start, end: i });
            }
            b'0'..=b'9' => {
                while i < bytes.len() && (bytes[i].is_ascii_alphanumeric() || bytes[i] == b'.') { i += 1; }
                out.push(Token { kind: TokenKind::Number, text: src[start..i].into(), start, end: i });
            }
            _ => {
                while i < bytes.len() && (bytes[i].is_ascii_alphanumeric() || bytes[i] == b'_' || bytes[i] == b'-') { i += 1; }
                if i == start { i += 1; }
                out.push(Token { kind: TokenKind::Ident, text: src[start..i].into(), start, end: i });
            }
        }
    }
    out.push(Token { kind: TokenKind::Eof, text: String::new(), start: bytes.len(), end: bytes.len() });
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn lex_version_directive() {
        let toks = tokenize("@version 0.1;");
        assert_eq!(toks[0].kind, TokenKind::AtIdent);
        assert_eq!(toks[0].text, "@version");
        assert_eq!(toks[1].text, "0.1");
        assert_eq!(toks[2].kind, TokenKind::Semi);
    }
}
