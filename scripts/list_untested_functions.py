"""
Lista, em Markdown, as funções sem teste dos arquivos Python alterados no PR.

O SonarQube Cloud mostra a cobertura por arquivo e por linha; este script
agrupa as linhas não cobertas por função, para o dev ver direto no resumo do
CI quais funções ainda faltam testar.

Uso (job sonarqube do CI, depois do pytest com --cov-report=xml):
    python scripts/list_untested_functions.py coverage.xml origin/develop

É só um relatório: sempre termina com código 0.
"""

import ast
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

MODULE_LEVEL = "(module level)"


def changed_python_files(base_ref):
    """Arquivos .py adicionados ou modificados em relação à branch de destino."""
    result = subprocess.run(
        [
            "git",
            "diff",
            "--name-only",
            "--diff-filter=AM",
            f"{base_ref}...HEAD",
            "--",
            "*.py",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    return {line.strip() for line in result.stdout.splitlines() if line.strip()}


def coverage_by_file(report_path, repo_root):
    """Lê o coverage.xml e devolve {arquivo: {linha: foi_executada}}."""
    root = ET.parse(report_path).getroot()
    sources = [Path(node.text) for node in root.iter("source") if node.text]
    files = {}
    for class_node in root.iter("class"):
        filename = class_node.get("filename", "")
        path = resolve_path(filename, sources, repo_root)
        if path is None:
            continue
        lines = files.setdefault(path, {})
        for line in class_node.iter("line"):
            number = int(line.get("number"))
            lines[number] = lines.get(number, False) or int(line.get("hits")) > 0
    return files


def resolve_path(filename, sources, repo_root):
    """O coverage.xml guarda o caminho relativo a cada <source>."""
    candidates = [repo_root / filename] + [source / filename for source in sources]
    for candidate in candidates:
        if candidate.is_file():
            try:
                return candidate.resolve().relative_to(repo_root).as_posix()
            except ValueError:
                continue
    return None


def function_ranges(source_code):
    """Devolve [(primeira_linha, última_linha, nome)] de cada função e método."""
    ranges = []

    def visit(node, prefix):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = f"{prefix}{child.name}"
                ranges.append((child.lineno, child.end_lineno, name))
                visit(child, f"{name}.")
            elif isinstance(child, ast.ClassDef):
                visit(child, f"{prefix}{child.name}.")
            else:
                visit(child, prefix)

    visit(ast.parse(source_code), "")
    return ranges


def owner_of(line_number, ranges):
    """Função mais interna que contém a linha."""
    owner = MODULE_LEVEL
    smallest = None
    for first, last, name in ranges:
        if first <= line_number <= last:
            size = last - first
            if smallest is None or size < smallest:
                owner, smallest = name, size
    return owner


def compact(numbers):
    """[1, 2, 3, 7] -> '1-3, 7'."""
    parts = []
    start = previous = None
    for number in sorted(numbers):
        if start is None:
            start = previous = number
        elif number == previous + 1:
            previous = number
        else:
            parts.append(f"{start}-{previous}" if start != previous else str(start))
            start = previous = number
    if start is not None:
        parts.append(f"{start}-{previous}" if start != previous else str(start))
    return ", ".join(parts)


def untested_rows(path, lines, repo_root):
    """Uma linha da tabela por função que tem linha não coberta."""
    ranges = function_ranges((repo_root / path).read_text(encoding="utf-8"))
    totals = {}
    for number, was_run in lines.items():
        owner = owner_of(number, ranges)
        total, missing = totals.setdefault(owner, [0, []])
        totals[owner][0] = total + 1
        if not was_run:
            missing.append(number)
    rows = []
    for name, (total, missing) in totals.items():
        if missing:
            rows.append((path, name, len(missing), total, compact(missing)))
    return rows


def main():
    if len(sys.argv) != 3:
        print("Usage: list_untested_functions.py <coverage.xml> <base-ref>")
        return 0

    report_path, base_ref = sys.argv[1], sys.argv[2]
    repo_root = Path.cwd().resolve()

    print("## Untested functions in the files changed by this PR\n")
    if not Path(report_path).is_file():
        print(f"Coverage report `{report_path}` not found.")
        return 0

    coverage = coverage_by_file(report_path, repo_root)
    changed = changed_python_files(base_ref)
    rows = []
    for path in sorted(changed & coverage.keys()):
        rows.extend(untested_rows(path, coverage[path], repo_root))

    if not rows:
        print("Every line of the changed files that counts for coverage is tested.")
        return 0

    print("| File | Function | Lines without a test | Line numbers |")
    print("|---|---|---|---|")
    for path, name, missing, total, numbers in rows:
        print(f"| `{path}` | `{name}` | {missing} of {total} | {numbers} |")
    print(
        "\nA function with logic (decides, calculates, validates, checks a"
        " permission or handles an error) needs a test. Code with no logic"
        " does not: say so in a PR comment."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
