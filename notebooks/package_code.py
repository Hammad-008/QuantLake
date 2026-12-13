"""Package the Colab study source without importing QuantLake or opening market data."""

from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile


def package(output_dir=None):
    folder = Path(__file__).resolve().parent
    root = folder.parent
    files = [
        root / "quantlake/__init__.py",
        root / "quantlake/warning_export.py",
        root / "sql/early_warning_panel.sql",
        root / "requirements-early-warning.txt",
        *sorted((root / "quantlake/early_warning").glob("*.py")),
    ]
    target = Path(output_dir or folder) / "quantlake_colab_code.zip"
    with TemporaryDirectory(dir=target.parent) as temp:
        pending = Path(temp) / target.name
        with ZipFile(pending, "w", compression=ZIP_DEFLATED) as bundle:
            for file in files:
                bundle.write(file, file.relative_to(root).as_posix())
        pending.replace(target)
    return target


if __name__ == "__main__":
    print(package())
