"""Auto-categorization engine mapping file extensions to category subfolders."""

from __future__ import annotations

from pathlib import Path

from core.models import CategoryRule

DEFAULT_CATEGORY_RULES: tuple[CategoryRule, ...] = (
    CategoryRule(
        name="Videos",
        subfolder_name="Videos",
        extensions=[".mp4", ".mkv", ".webm", ".avi", ".mov", ".flv", ".wmv", ".m4v", ".ts"],
    ),
    CategoryRule(
        name="Music",
        subfolder_name="Music",
        extensions=[".mp3", ".m4a", ".flac", ".wav", ".ogg", ".opus", ".aac", ".wma"],
    ),
    CategoryRule(
        name="Documents",
        subfolder_name="Documents",
        extensions=[
            ".pdf",
            ".doc",
            ".docx",
            ".xls",
            ".xlsx",
            ".ppt",
            ".pptx",
            ".txt",
            ".csv",
            ".epub",
            ".md",
            ".rtf",
        ],
    ),
    CategoryRule(
        name="Compressed",
        subfolder_name="Compressed",
        extensions=[
            ".zip",
            ".rar",
            ".7z",
            ".tar",
            ".gz",
            ".bz2",
            ".xz",
            ".zst",
            ".tgz",
            ".tar.gz",
            ".tar.xz",
        ],
    ),
    CategoryRule(
        name="Programs",
        subfolder_name="Programs",
        extensions=[
            ".exe",
            ".msi",
            ".appimage",
            ".deb",
            ".rpm",
            ".dmg",
            ".pkg",
            ".apk",
            ".sh",
            ".bat",
        ],
    ),
    CategoryRule(
        name="Other",
        subfolder_name="Other",
        extensions=[],
    ),
)


def normalize_extension(ext: str) -> str:
    cleaned = ext.strip().lower()
    if not cleaned:
        return ""
    return cleaned if cleaned.startswith(".") else f".{cleaned}"


class Categorizer:
    """Resolves category names and target save folders based on file extensions."""

    def __init__(self, rules: list[CategoryRule] | None = None) -> None:
        self._rules = list(rules) if rules is not None else [
            CategoryRule(r.name, r.subfolder_name, list(r.extensions))
            for r in DEFAULT_CATEGORY_RULES
        ]

    @property
    def rules(self) -> list[CategoryRule]:
        return list(self._rules)

    def update_rules(self, rules: list[CategoryRule]) -> None:
        self._rules = list(rules)

    def categorize_filename(self, file_name: str) -> str:
        """Return matching category name ('Videos', 'Music', ..., or 'Other')."""
        lower_name = file_name.strip().lower()
        if not lower_name:
            return "Other"

        # Check compound extensions (e.g., .tar.gz) first, then single suffix
        for rule in self._rules:
            if rule.name == "Other":
                continue
            for raw_ext in rule.extensions:
                ext = normalize_extension(raw_ext)
                if ext and lower_name.endswith(ext):
                    return rule.name

        suffix = Path(lower_name).suffix
        if suffix:
            for rule in self._rules:
                if suffix in {normalize_extension(e) for e in rule.extensions}:
                    return rule.name

        return "Other"

    def resolve_save_dir(
        self,
        base_dir: Path,
        file_name: str,
        *,
        auto_categorize: bool = True,
        explicit_category: str | None = None,
    ) -> tuple[str, Path]:
        """Compute (category_name, destination_directory) for a download."""
        category = explicit_category or self.categorize_filename(file_name)
        if not auto_categorize:
            return category, base_dir

        subfolder = category
        for rule in self._rules:
            if rule.name == category:
                subfolder = rule.subfolder_name or rule.name
                break
        return category, base_dir / subfolder
