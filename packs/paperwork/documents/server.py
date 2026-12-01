"""Local documents MCP server with symlink-safe root-confined filesystem access.

This reference MCP server exposes four tools:
- read_document (R0): Read a document from the workspace
- list_documents (R0): List all documents in the workspace
- archive_document (R2): Move a document to archive subdirectory
- write_note (R2): Write a plain text note to the workspace

All paths are strictly confined to the workspace root via Path.resolve().is_relative_to(root).
"""

from __future__ import annotations

import sys
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations


def _is_safe_path(path: Path, root: Path) -> bool:
    """Check if resolved path is within root (rejects symlink escapes).

    Args:
        path: Path to check
        root: Root directory constraint

    Returns:
        True if path is safe, False otherwise
    """
    try:
        resolved = path.resolve(strict=False)
        return resolved.is_relative_to(root)
    except (ValueError, OSError, RuntimeError):
        return False


def create_documents_server(workspace_root: str) -> MCPServer:
    """Create a documents MCP server for a workspace.

    Args:
        workspace_root: Absolute path to workspace root directory

    Returns:
        Configured MCPServer instance
    """
    root = Path(workspace_root).resolve()
    root.mkdir(parents=True, exist_ok=True)

    server = MCPServer("documents")

    def workspace_path(relative_path: str) -> Path:
        path = Path(relative_path)
        if path.anchor or not _is_safe_path(root / path, root):
            raise ToolError("Path escapes workspace boundary")
        return root / path

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def read_document(path: str) -> str:
        """Read the contents of a document file (R0: read-only).

        Args:
            path: Relative path to document within workspace

        Returns:
            Document content as string

        Raises:
            ToolError: If path is unsafe or file cannot be read
        """
        file_path = workspace_path(path)

        if not file_path.exists():
            raise ToolError("File not found")

        if not file_path.is_file():
            raise ToolError("Not a file")

        try:
            return file_path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            raise ToolError("Failed to read file") from None

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def list_documents(pattern: str = "*") -> str:
        """List all documents in the workspace (R0: read-only).

        Args:
            pattern: Optional glob pattern to filter files (e.g., '*.txt')

        Returns:
            Newline-separated list of file paths

        Raises:
            ToolError: If listing fails
        """
        try:
            files = sorted(root.glob(pattern))
            # Filter to files only and check safety
            safe_files = [
                f.relative_to(root) for f in files if f.is_file() and _is_safe_path(f, root)
            ]
            if not safe_files:
                return "No files found"
            return "\n".join(str(f) for f in safe_files)
        except (OSError, ValueError):
            raise ToolError("Failed to list documents") from None

    @server.tool()
    def archive_document(path: str) -> str:
        """Move a document to the archive subdirectory (R2: local mutable).

        Args:
            path: Relative path to document to archive

        Returns:
            Success message

        Raises:
            ToolError: If path is unsafe or archiving fails
        """
        file_path = workspace_path(path)

        if not file_path.exists():
            raise ToolError("File not found")

        if not file_path.is_file():
            raise ToolError("Not a file")

        archive_dir = root / "archive"
        dest = archive_dir / file_path.name
        if not _is_safe_path(archive_dir, root) or not _is_safe_path(dest, root):
            raise ToolError("Path escapes workspace boundary")
        if file_path.is_symlink() or dest.is_symlink() or dest.exists():
            raise ToolError("Source must be a regular file and archive destination must be unused")

        try:
            archive_dir.mkdir(exist_ok=True)
            file_path.rename(dest)
        except OSError:
            raise ToolError("Failed to archive document") from None
        return f"Archived {file_path.name} to archive/{file_path.name}"

    @server.tool()
    def write_note(filename: str, content: str) -> str:
        """Write a plain text note to the workspace (R2: local mutable).

        Args:
            filename: Name of the note file
            content: Content to write to the note

        Returns:
            Success message

        Raises:
            ToolError: If filename is unsafe or writing fails
        """
        # Sanitize filename (no path separators)
        if any(character in filename for character in ("/", "\\", ":")):
            raise ToolError("Filename must not contain path separators or a drive prefix")
        if not filename or filename in (".", ".."):
            raise ToolError("Filename is required")
        file_path = workspace_path(filename)

        try:
            file_path.write_text(content, encoding="utf-8")
            return f"Note written to {filename}"
        except (OSError, UnicodeError):
            raise ToolError("Failed to write note") from None

    return server


def main() -> None:
    """Main entry point for stdio server."""
    if len(sys.argv) < 2:
        print("Usage: python server.py <workspace_root>", file=sys.stderr)
        sys.exit(1)

    workspace_root = sys.argv[1]
    server = create_documents_server(workspace_root)

    # Run server over stdio (default transport)
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
