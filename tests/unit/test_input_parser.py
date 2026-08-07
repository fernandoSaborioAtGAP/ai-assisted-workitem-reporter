"""Unit tests for input_parser: file classification and directory walking."""

from __future__ import annotations

from pathlib import Path

import pytest

from workitem_agent.input_parser import (
    ParsedInput,
    _classify_file,
    _format_as_code_block,
    parse_input,
)

# ---------------------------------------------------------------------------
# _classify_file
# ---------------------------------------------------------------------------


class TestClassifyFile:
    def test_md_is_text(self, tmp_path: Path) -> None:
        f = tmp_path / "readme.md"
        f.write_text("hello")
        assert _classify_file(f) == "text"

    def test_txt_is_text(self, tmp_path: Path) -> None:
        f = tmp_path / "notes.txt"
        f.write_text("hello")
        assert _classify_file(f) == "text"

    def test_no_extension_is_text(self, tmp_path: Path) -> None:
        f = tmp_path / "Makefile"
        f.write_text("all:")
        assert _classify_file(f) == "text"

    def test_cs_is_code(self, tmp_path: Path) -> None:
        f = tmp_path / "Program.cs"
        f.write_text("class Foo {}")
        assert _classify_file(f) == "code"

    def test_py_is_code(self, tmp_path: Path) -> None:
        f = tmp_path / "main.py"
        f.write_text("print('hi')")
        assert _classify_file(f) == "code"

    def test_log_is_code(self, tmp_path: Path) -> None:
        f = tmp_path / "error.log"
        f.write_text("ERROR: something went wrong")
        assert _classify_file(f) == "code"

    def test_json_is_code(self, tmp_path: Path) -> None:
        f = tmp_path / "config.json"
        f.write_text('{"key": "value"}')
        assert _classify_file(f) == "code"

    def test_png_is_image(self, tmp_path: Path) -> None:
        f = tmp_path / "shot.png"
        f.write_bytes(b"\x89PNG\r\n\x1a\n")
        assert _classify_file(f) == "image"

    def test_jpg_is_image(self, tmp_path: Path) -> None:
        f = tmp_path / "photo.jpg"
        f.write_bytes(b"\xff\xd8\xff")
        assert _classify_file(f) == "image"

    def test_pdf_is_binary(self, tmp_path: Path) -> None:
        f = tmp_path / "doc.pdf"
        f.write_bytes(b"%PDF-1.4")
        assert _classify_file(f) == "binary"

    def test_unknown_utf8_is_code(self, tmp_path: Path) -> None:
        f = tmp_path / "config.cfg"
        f.write_text("key=value")
        assert _classify_file(f) == "code"

    def test_unknown_binary_is_binary(self, tmp_path: Path) -> None:
        f = tmp_path / "blob.bin"
        f.write_bytes(bytes(range(256)))
        assert _classify_file(f) == "binary"


# ---------------------------------------------------------------------------
# _format_as_code_block
# ---------------------------------------------------------------------------


class TestFormatAsCodeBlock:
    def test_cs_gets_csharp_hint(self, tmp_path: Path) -> None:
        f = tmp_path / "Foo.cs"
        f.write_text("class Foo {}")
        result = _format_as_code_block(f)
        assert result.startswith("```csharp\n")
        assert "class Foo {}" in result
        assert result.endswith("\n```")

    def test_log_gets_no_hint(self, tmp_path: Path) -> None:
        f = tmp_path / "app.log"
        f.write_text("ERROR: boom")
        result = _format_as_code_block(f)
        assert result.startswith("```\n")

    def test_filename_included_in_block(self, tmp_path: Path) -> None:
        f = tmp_path / "script.py"
        f.write_text("pass")
        result = _format_as_code_block(f)
        assert "# file: script.py" in result


# ---------------------------------------------------------------------------
# parse_input — single file
# ---------------------------------------------------------------------------


class TestParseInputSingleFile:
    def test_reads_md_file(self, tmp_path: Path) -> None:
        f = tmp_path / "issue.md"
        f.write_text("# Bug\nSomething is broken.")
        result = parse_input(f)
        assert result.text_content == ["# Bug\nSomething is broken."]
        assert result.attachment_paths == []

    def test_missing_file_raises(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            parse_input(tmp_path / "nonexistent.md")


# ---------------------------------------------------------------------------
# parse_input — directory
# ---------------------------------------------------------------------------

SAMPLE_DIR = Path(__file__).parent.parent / "fixtures" / "sample-dir"


class TestParseInputDirectory:
    def test_empty_directory(self, tmp_path: Path) -> None:
        result = parse_input(tmp_path)
        assert result == ParsedInput()

    def test_gitkeep_placeholder_ignored(self, tmp_path: Path) -> None:
        (tmp_path / ".gitkeep").write_text("")
        result = parse_input(tmp_path)
        assert result == ParsedInput()

    def test_whitespace_only_text_file_ignored(self, tmp_path: Path) -> None:
        (tmp_path / "placeholder.md").write_text("   \n\t\n")
        result = parse_input(tmp_path)
        assert result == ParsedInput()

    def test_classifies_md_and_cs_and_log(self, tmp_path: Path) -> None:
        (tmp_path / "desc.md").write_text("# Issue\nDescription here.")
        (tmp_path / "code.cs").write_text("class A {}")
        (tmp_path / "run.log").write_text("ERROR: timeout")
        result = parse_input(tmp_path)
        assert len(result.text_content) == 3
        assert result.attachment_paths == []

    def test_md_content_raw(self, tmp_path: Path) -> None:
        (tmp_path / "desc.md").write_text("Hello world")
        result = parse_input(tmp_path)
        assert "Hello world" in result.text_content[0]
        assert "```" not in result.text_content[0]

    def test_cs_wrapped_in_csharp_fence(self, tmp_path: Path) -> None:
        (tmp_path / "code.cs").write_text("class A {}")
        result = parse_input(tmp_path)
        combined = "\n".join(result.text_content)
        assert "```csharp" in combined

    def test_log_wrapped_in_bare_fence(self, tmp_path: Path) -> None:
        (tmp_path / "run.log").write_text("ERROR: oops")
        result = parse_input(tmp_path)
        combined = "\n".join(result.text_content)
        assert "```\n" in combined

    def test_png_goes_to_attachment_paths(self, tmp_path: Path) -> None:
        png = tmp_path / "shot.png"
        png.write_bytes(b"\x89PNG\r\n\x1a\n")
        result = parse_input(tmp_path)
        assert result.text_content == []
        assert png in result.attachment_paths

    def test_binary_pdf_goes_to_attachment_paths(self, tmp_path: Path) -> None:
        pdf = tmp_path / "doc.pdf"
        pdf.write_bytes(b"%PDF-1.4")
        result = parse_input(tmp_path)
        assert pdf in result.attachment_paths

    def test_sample_dir_fixture(self) -> None:
        if not SAMPLE_DIR.exists():
            pytest.skip("sample-dir fixture not present")
        result = parse_input(SAMPLE_DIR)
        combined = "\n".join(result.text_content)
        assert "```csharp" in combined, "C# file should produce a csharp code block"
        assert len(result.attachment_paths) >= 1, "PNG should be in attachment_paths"
        png_names = [p.name for p in result.attachment_paths]
        assert "screenshot.png" in png_names

    def test_subdirectory_files_included(self, tmp_path: Path) -> None:
        sub = tmp_path / "sub"
        sub.mkdir()
        (sub / "deep.md").write_text("Nested content")
        result = parse_input(tmp_path)
        combined = "\n".join(result.text_content)
        assert "Nested content" in combined
