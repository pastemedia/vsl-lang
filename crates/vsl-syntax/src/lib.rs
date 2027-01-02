//! UTF-8 lexer (with comment skipping) and bounded recursive-descent AST parser for VSL Rust core.

pub const MAX_SOURCE_BYTES: usize = 16 * 1024 * 1024;
pub const MAX_AST_DEPTH: usize = 64;
pub const MAX_NODES: usize = 50_000;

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

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Declaration {
    pub name: String,
    pub values: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Keyframe {
    pub time: String,
    pub values: Vec<String>,
    pub easing: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TrackNode {
    pub target: String,
    pub keys: Vec<Keyframe>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BlockNode {
    pub kind: String,
    pub name: String,
    pub declarations: Vec<Declaration>,
    pub children: Vec<BlockNode>,
    pub tracks: Vec<TrackNode>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Module {
    pub version: Option<String>,
    pub nodes: Vec<BlockNode>,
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
        // Skip line comments `// ...`
        if b == b'/' && i + 1 < bytes.len() && bytes[i + 1] == b'/' {
            i += 2;
            while i < bytes.len() && bytes[i] != b'\n' {
                i += 1;
            }
            continue;
        }
        // Skip block comments `/* ... */`
        if b == b'/' && i + 1 < bytes.len() && bytes[i + 1] == b'*' {
            i += 2;
            while i + 1 < bytes.len() && !(bytes[i] == b'*' && bytes[i + 1] == b'/') {
                i += 1;
            }
            i = if i + 1 < bytes.len() { i + 2 } else { bytes.len() };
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
                while i < bytes.len() && (bytes[i].is_ascii_alphanumeric() || bytes[i] == b'_' || bytes[i] == b'-') { i += 1; }
                out.push(Token { kind: TokenKind::Color, text: src[start..i].into(), start, end: i });
            }
            b'"' => {
                i += 1;
                while i < bytes.len() && bytes[i] != b'"' {
                    if bytes[i] == b'\\' && i + 1 < bytes.len() {
                        i += 1;
                        let ch_len = src[i..].chars().next().map(|c| c.len_utf8()).unwrap_or(1);
                        i += ch_len;
                    } else {
                        let ch_len = src[i..].chars().next().map(|c| c.len_utf8()).unwrap_or(1);
                        i += ch_len;
                    }
                }
                if i < bytes.len() { i += 1; }
                out.push(Token { kind: TokenKind::StringLit, text: src[start..i].into(), start, end: i });
            }
            b'-' if i + 1 < bytes.len() && bytes[i + 1].is_ascii_digit() => {
                i += 1;
                while i < bytes.len() && (bytes[i].is_ascii_alphanumeric() || bytes[i] == b'.' || bytes[i] == b'%') { i += 1; }
                out.push(Token { kind: TokenKind::Number, text: src[start..i].into(), start, end: i });
            }
            b'0'..=b'9' => {
                while i < bytes.len() && (bytes[i].is_ascii_alphanumeric() || bytes[i] == b'.' || bytes[i] == b'%') { i += 1; }
                out.push(Token { kind: TokenKind::Number, text: src[start..i].into(), start, end: i });
            }
            _ => {
                while i < bytes.len() && (bytes[i].is_ascii_alphanumeric() || bytes[i] == b'_' || bytes[i] == b'-') { i += 1; }
                if i == start {
                    // Advance by full UTF-8 scalar width so multibyte characters never slice mid-codepoint
                    let ch_len = src[start..].chars().next().map(|c| c.len_utf8()).unwrap_or(1);
                    i = start + ch_len;
                }
                out.push(Token { kind: TokenKind::Ident, text: src[start..i].into(), start, end: i });
            }
        }
    }
    out.push(Token { kind: TokenKind::Eof, text: String::new(), start: bytes.len(), end: bytes.len() });
    out
}

struct Parser {
    toks: Vec<Token>,
    pos: usize,
    depth: usize,
    node_count: usize,
}

impl Parser {
    fn new(toks: Vec<Token>) -> Self {
        Self { toks, pos: 0, depth: 0, node_count: 0 }
    }

    fn peek(&self, offset: usize) -> &Token {
        let idx = self.pos + offset;
        if idx < self.toks.len() { &self.toks[idx] } else { self.toks.last().unwrap() }
    }

    fn advance(&mut self) -> Token {
        let t = self.peek(0).clone();
        if self.pos + 1 < self.toks.len() {
            self.pos += 1;
        }
        t
    }

    fn skip_to_semi(&mut self) {
        while !matches!(self.peek(0).kind, TokenKind::Semi | TokenKind::RBrace | TokenKind::Eof) {
            self.advance();
        }
        if self.peek(0).kind == TokenKind::Semi {
            self.advance();
        }
    }

    fn skip_rule_block(&mut self) {
        self.advance(); // 'rule'
        while !matches!(self.peek(0).kind, TokenKind::LBrace | TokenKind::Eof) {
            self.advance();
        }
        if self.peek(0).kind == TokenKind::LBrace {
            self.advance();
            let mut brace = 1usize;
            while brace > 0 && self.peek(0).kind != TokenKind::Eof {
                match self.advance().kind {
                    TokenKind::LBrace => brace += 1,
                    TokenKind::RBrace => brace -= 1,
                    _ => {}
                }
            }
        }
    }

    fn parse_module(&mut self) -> Result<Module, String> {
        let mut version = None;
        let mut nodes = Vec::new();
        while self.peek(0).kind != TokenKind::Eof {
            let t = self.peek(0).clone();
            if t.kind == TokenKind::AtIdent && t.text == "@version" {
                self.advance();
                let v = self.advance();
                if self.peek(0).kind == TokenKind::Semi { self.advance(); }
                version = Some(v.text);
            } else if t.kind == TokenKind::AtIdent && t.text == "@import" {
                self.advance();
                self.skip_to_semi();
            } else if t.kind == TokenKind::Ident && t.text == "rule" {
                self.skip_rule_block();
            } else if t.kind == TokenKind::Ident {
                nodes.push(self.parse_block()?);
            } else {
                return Err(format!("Unexpected token '{}' at module top level", t.text));
            }
        }
        Ok(Module { version, nodes })
    }

    fn parse_block(&mut self) -> Result<BlockNode, String> {
        self.depth += 1;
        self.node_count += 1;
        if self.depth > MAX_AST_DEPTH {
            return Err(format!("Maximum nesting depth ({}) exceeded", MAX_AST_DEPTH));
        }
        if self.node_count > MAX_NODES {
            return Err(format!("Maximum node count ({}) exceeded", MAX_NODES));
        }
        let kind = self.advance().text;
        let name_tok = self.advance();
        if self.peek(0).kind != TokenKind::LBrace {
            return Err(format!("Expected '{{' after '{} {}'", kind, name_tok.text));
        }
        self.advance();

        let mut declarations = Vec::new();
        let mut children = Vec::new();
        let mut tracks = Vec::new();

        while !matches!(self.peek(0).kind, TokenKind::RBrace | TokenKind::Eof) {
            let t0 = self.peek(0).clone();
            let t1 = self.peek(1).clone();
            if t0.kind == TokenKind::Ident && t0.text == "track" {
                tracks.push(self.parse_track()?);
            } else if t0.kind == TokenKind::Ident && t0.text == "rule" {
                self.skip_rule_block();
            } else if t0.kind == TokenKind::Ident && t1.kind == TokenKind::Colon {
                declarations.push(self.parse_decl());
            } else if t0.kind == TokenKind::Ident && t1.kind == TokenKind::Ident {
                children.push(self.parse_block()?);
            } else {
                self.skip_to_semi();
            }
        }
        if self.peek(0).kind != TokenKind::RBrace {
            return Err(format!("Unclosed block '{} {}'", kind, name_tok.text));
        }
        self.advance();
        self.depth -= 1;
        Ok(BlockNode { kind, name: name_tok.text, declarations, children, tracks })
    }

    fn parse_decl(&mut self) -> Declaration {
        let name = self.advance().text;
        self.advance(); // ':'
        let mut values = Vec::new();
        let mut paren_depth = 0usize;
        while !matches!(self.peek(0).kind, TokenKind::Semi | TokenKind::RBrace | TokenKind::Eof) || paren_depth > 0 {
            if self.peek(0).kind == TokenKind::Eof { break; }
            let tok = self.advance();
            match tok.kind {
                TokenKind::LParen => {
                    paren_depth += 1;
                    if let Some(last) = values.last_mut() {
                        *last = format!("{}(", last);
                    } else {
                        values.push("(".into());
                    }
                }
                TokenKind::RParen => {
                    paren_depth = paren_depth.saturating_sub(1);
                    if let Some(last) = values.last_mut() {
                        *last = format!("{})", last);
                    }
                }
                TokenKind::Comma => {
                    if paren_depth > 0 {
                        if let Some(last) = values.last_mut() {
                            *last = format!("{}, ", last);
                        }
                    }
                }
                _ => {
                    if paren_depth > 0 {
                        if let Some(last) = values.last_mut() {
                            *last = format!("{}{}", last, tok.text);
                        } else {
                            values.push(tok.text);
                        }
                    } else {
                        values.push(tok.text);
                    }
                }
            }
        }
        if self.peek(0).kind == TokenKind::Semi { self.advance(); }
        Declaration { name, values }
    }

    fn parse_track(&mut self) -> Result<TrackNode, String> {
        self.advance(); // 'track'
        let mut target = self.advance().text;
        while self.peek(0).kind == TokenKind::Dot {
            self.advance();
            target.push('.');
            target.push_str(&self.advance().text);
        }
        if self.peek(0).kind != TokenKind::LBrace {
            return Err(format!("Expected '{{' after 'track {}'", target));
        }
        self.advance();
        let mut keys = Vec::new();
        while !matches!(self.peek(0).kind, TokenKind::RBrace | TokenKind::Eof) {
            if self.peek(0).text != "key" {
                self.skip_to_semi();
                continue;
            }
            self.advance(); // 'key'
            let time = self.advance().text;
            if self.peek(0).kind == TokenKind::Colon { self.advance(); }
            let mut values = Vec::new();
            let mut easing = None;
            while !matches!(self.peek(0).kind, TokenKind::Semi | TokenKind::RBrace | TokenKind::Eof) {
                if self.peek(0).text == "ease" && self.peek(1).kind == TokenKind::LParen {
                    self.advance(); // 'ease'
                    self.advance(); // '('
                    let mut e_name = String::new();
                    let mut depth = 1usize;
                    while depth > 0 && self.peek(0).kind != TokenKind::Eof {
                        let tok = self.advance();
                        match tok.kind {
                            TokenKind::LParen => {
                                depth += 1;
                                e_name.push('(');
                            }
                            TokenKind::RParen => {
                                depth -= 1;
                                if depth > 0 {
                                    e_name.push(')');
                                }
                            }
                            TokenKind::Comma => {
                                e_name.push_str(", ");
                            }
                            _ => {
                                e_name.push_str(&tok.text);
                            }
                        }
                    }
                    easing = Some(e_name);
                    break;
                }
                values.push(self.advance().text);
                if self.peek(0).kind == TokenKind::Comma { self.advance(); }
            }
            if self.peek(0).kind == TokenKind::Semi { self.advance(); }
            keys.push(Keyframe { time, values, easing });
        }
        if self.peek(0).kind == TokenKind::RBrace { self.advance(); }
        Ok(TrackNode { target, keys })
    }
}

pub fn parse_source(src: &str) -> Result<Module, String> {
    if src.len() > MAX_SOURCE_BYTES {
        return Err(format!("Source size ({}) exceeds maximum limit ({} bytes)", src.len(), MAX_SOURCE_BYTES));
    }
    let toks = tokenize(src);
    let mut parser = Parser::new(toks);
    parser.parse_module()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn lex_version_directive_and_utf8_safety() {
        let toks = tokenize("@version 0.1; // trailing comment • नमस्ते ꯃৈতৈ");
        assert_eq!(toks[0].kind, TokenKind::AtIdent);
        assert_eq!(toks[0].text, "@version");
        assert_eq!(toks[1].text, "0.1");
        assert_eq!(toks[2].kind, TokenKind::Semi);
        assert_eq!(toks[3].kind, TokenKind::Eof);

        // Unquoted multibyte UTF-8 must never panic on char boundaries
        let utf8_toks = tokenize("नमस्ते বাংলা ꯃৈতৈ");
        assert!(utf8_toks.len() >= 3);
    }

    #[test]
    fn parse_nested_scene_rule_and_cubic_bezier_track() {
        let src = r#"
            @version 0.3;
            video promo {
                size: 1080px 1920px;
                fps: ratio(30000, 1001);
                duration: 10s;
                rule .caption {
                    font-size: 48px;
                }
                scene opening {
                    start: 0s;
                    duration: 5s;
                    text headline {
                        content: "Hello";
                    }
                    track headline.opacity {
                        key 0s: 0;
                        key 1s: 1 ease(cubic-bezier(0.16, 1.0, 0.3, 1.0));
                    }
                }
            }
        "#;
        let m = parse_source(src).expect("should parse");
        assert_eq!(m.version.as_deref(), Some("0.3"));
        assert_eq!(m.nodes.len(), 1);
        let video = &m.nodes[0];
        assert_eq!(video.name, "promo");
        assert_eq!(video.children.len(), 1);
        let scene = &video.children[0];
        assert_eq!(scene.tracks.len(), 1);
        assert_eq!(scene.tracks[0].target, "headline.opacity");
        assert_eq!(scene.tracks[0].keys[1].easing.as_deref(), Some("cubic-bezier(0.16, 1.0, 0.3, 1.0)"));
    }

    #[test]
    fn rejects_excessive_nesting() {
        let mut src = String::from("@version 0.1; ");
        for i in 0..=MAX_AST_DEPTH {
            src.push_str(&format!("group g{} {{ ", i));
        }
        for _ in 0..=MAX_AST_DEPTH {
            src.push_str("} ");
        }
        assert!(parse_source(&src).is_err());
    }
}
