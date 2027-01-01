"""Small shared guards for CEH CLIs that write local artifacts."""

from __future__ import annotations

from pathlib import Path


def ensure_distinct_paths(paths: dict[str, Path]) -> None:
    seen: dict[Path, str] = {}
    for label, path in paths.items():
        resolved = path.resolve()
        if resolved in seen:
            raise ValueError(f"{label} aliases {seen[resolved]}: {resolved}")
        seen[resolved] = label


def guard_output_path(
    output: str | Path | None,
    inputs: dict[str, Path | None],
    *,
    output_label: str,
) -> None:
    if output is None or str(output) == "-":
        return
    paths: dict[str, Path] = {
        label: path for label, path in inputs.items() if isinstance(path, Path)
    }
    paths[output_label] = Path(output)
    ensure_distinct_paths(paths)
