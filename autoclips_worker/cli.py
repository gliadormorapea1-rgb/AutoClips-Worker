import argparse
from pathlib import Path

from .processor import create_vertical_clip


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Create an Arabic-captioned vertical preview from an authorized local video file."
    )
    parser.add_argument("input_file", type=Path, help="Path to a local video file; remote URLs are not accepted.")
    parser.add_argument("--output-dir", type=Path, default=Path("./previews"))
    parser.add_argument("--target-seconds", type=float, default=60.0)
    parser.add_argument("--max-source-seconds", type=float, default=900.0)
    args = parser.parse_args()

    output = create_vertical_clip(
        args.input_file,
        args.output_dir,
        target_seconds=args.target_seconds,
        max_source_seconds=args.max_source_seconds,
    )
    print(f"Preview created: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
