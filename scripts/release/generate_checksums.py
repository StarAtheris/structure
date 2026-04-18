from __future__ import annotations

import argparse
import hashlib
from pathlib import Path


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate SHA256 checksums for release artifacts.")
    parser.add_argument("--dist-dir", default="dist", help="Directory containing built artifacts.")
    parser.add_argument("--output", default="dist/SHA256SUMS.txt", help="Output checksum file path.")
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    dist_dir = Path(args.dist_dir)
    if not dist_dir.exists() or not dist_dir.is_dir():
        raise ValueError(f"Dist directory not found: {dist_dir}")

    artifacts = sorted(dist_dir.glob("*.whl")) + sorted(dist_dir.glob("*.tar.gz"))
    if not artifacts:
        raise ValueError(f"No .whl or .tar.gz artifacts found in {dist_dir}")

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    lines = [f"{_sha256_file(item)}  {item.name}" for item in artifacts]
    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"Wrote checksums for {len(artifacts)} artifacts to {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
