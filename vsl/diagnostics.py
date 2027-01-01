"""Structured diagnostics for VSL compiler, linter, patcher, and LSP."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class Span:
    """Byte-offset and line/column source span (1-indexed line/col)."""

    start: int
    end: int
    line: int
    col: int
    end_line: int = 0
    end_col: int = 0
    file: str = "<memory>"

    def __post_init__(self) -> None:
        if self.end_line == 0:
            object.__setattr__(self, "end_line", self.line)
        if self.end_col == 0:
            object.__setattr__(self, "end_col", self.col + max(0, self.end - self.start))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "file": self.file,
            "start": self.start,
            "end": self.end,
            "line": self.line,
            "col": self.col,
            "endLine": self.end_line,
            "endCol": self.end_col,
        }


@dataclass
class Diagnostic:
    """Machine-readable diagnostic with optional AI repair hint."""

    code: str
    severity: str  # "error" | "warning" | "info"
    message: str
    span: Optional[Span] = None
    expected_type: Optional[str] = None
    related_target: Optional[str] = None
    suggested_repair: Optional[str] = None
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
        }
        if self.span is not None:
            out["span"] = self.span.to_dict()
        if self.expected_type is not None:
            out["expectedType"] = self.expected_type
        if self.related_target is not None:
            out["relatedTarget"] = self.related_target
        if self.suggested_repair is not None:
            out["suggestedRepair"] = self.suggested_repair
        if self.details:
            out["details"] = self.details
        return out

    def format_human(self) -> str:
        loc = ""
        if self.span is not None:
            loc = f"{self.span.file}:{self.span.line}:{self.span.col}: "
        base = f"{loc}{self.severity}[{self.code}]: {self.message}"
        if self.suggested_repair:
            base += f"\n  hint: {self.suggested_repair}"
        return base


class DiagnosticBag:
    """Collects diagnostics with helper constructors."""

    def __init__(self) -> None:
        self.items: List[Diagnostic] = []

    def add(self, diag: Diagnostic) -> None:
        self.items.append(diag)

    def error(
        self,
        code: str,
        message: str,
        span: Optional[Span] = None,
        *,
        expected_type: Optional[str] = None,
        related_target: Optional[str] = None,
        suggested_repair: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.items.append(
            Diagnostic(
                code=code,
                severity="error",
                message=message,
                span=span,
                expected_type=expected_type,
                related_target=related_target,
                suggested_repair=suggested_repair,
                details=details or {},
            )
        )

    def warning(
        self,
        code: str,
        message: str,
        span: Optional[Span] = None,
        *,
        related_target: Optional[str] = None,
        suggested_repair: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.items.append(
            Diagnostic(
                code=code,
                severity="warning",
                message=message,
                span=span,
                related_target=related_target,
                suggested_repair=suggested_repair,
                details=details or {},
            )
        )

    def info(
        self,
        code: str,
        message: str,
        span: Optional[Span] = None,
        *,
        related_target: Optional[str] = None,
    ) -> None:
        self.items.append(
            Diagnostic(
                code=code,
                severity="info",
                message=message,
                span=span,
                related_target=related_target,
            )
        )

    @property
    def has_errors(self) -> bool:
        return any(d.severity == "error" for d in self.items)

    def to_list(self) -> List[Dict[str, Any]]:
        return [d.to_dict() for d in self.items]


class VslError(Exception):
    """Raised when compilation or execution halts on fatal errors."""

    def __init__(self, message: str, diagnostics: Optional[List[Diagnostic]] = None) -> None:
        super().__init__(message)
        self.diagnostics = diagnostics or []
