"""Handle native Windows startup before importing the command implementations."""

from __future__ import annotations

import sys

from project_standards._version import package_version

_WINDOWS_LIMITATION = (
    "Only --help and --version are available on native Windows. Use Linux or macOS to run commands."
)


def _windows_exit(
    script: str, argv: list[str] | None = None, *, error_status: int = 2
) -> int | None:
    if sys.platform != "win32":
        return None

    match sys.argv[1:] if argv is None else argv:
        case ["--version"]:
            print(f"{script} {package_version()}")
            return 0
        case ["-h" | "--help"]:
            print(f"usage: {script} [--help | --version]\n\n{_WINDOWS_LIMITATION}")
            return 0
        case _:
            print(f"{script}: {_WINDOWS_LIMITATION}", file=sys.stderr)
            return error_status


def project_standards(argv: list[str] | None = None) -> int:
    if (status := _windows_exit("project-standards", argv)) is not None:
        return status
    from project_standards.cli import main

    return main(argv)


def validate_frontmatter(argv: list[str] | None = None) -> int:
    if (status := _windows_exit("validate-frontmatter", argv)) is not None:
        return status
    from project_standards.validate_frontmatter import main

    return main(argv)


def validate_id(argv: list[str] | None = None) -> int:
    if (status := _windows_exit("validate-id", argv)) is not None:
        return status
    from project_standards.validate_id import main

    return main(argv)


def sync_vscode_colors() -> int | None:
    if (status := _windows_exit("sync-vscode-colors", error_status=1)) is not None:
        return status
    from project_standards.sync_vscode_colors import main

    return main()


def sync_standards_include() -> int | None:
    if (status := _windows_exit("sync-standards-include", error_status=1)) is not None:
        return status
    from project_standards.sync_standards_include import main

    return main()


def format_frontmatter(argv: list[str] | None = None) -> int:
    if (status := _windows_exit("format-frontmatter", argv)) is not None:
        return status
    from project_standards.format_frontmatter import main

    return main(argv)


def validate_references(argv: list[str] | None = None) -> int:
    if (status := _windows_exit("validate-references", argv)) is not None:
        return status
    from project_standards.validate_references import main

    return main(argv)
