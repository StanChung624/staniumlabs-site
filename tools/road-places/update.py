#!/usr/bin/env python3
"""Prepare and validate both datasets before publishing any changes."""
import argparse
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import check
import fetch

HERE = Path(__file__).resolve().parent
PUBLIC = HERE.parents[1] / "waymate/places"


def publish(new, published, changed):
    # Stage on the destination filesystem. Install each manifest last.
    with TemporaryDirectory(dir=published, ignore_cleanup_errors=True) as tmp:
        stage = Path(tmp)
        paths = [name + ext for name in changed for ext in (".wmplaces", ".json")]
        for file in paths:
            shutil.copy2(published / file, stage / ("old-" + file))
            shutil.copy2(new / file, stage / file)
        installed = []
        try:
            for file in paths:
                (stage / file).replace(published / file)
                installed.append(file)
        except BaseException:
            for file in reversed(installed):
                (stage / ("old-" + file)).replace(published / file)
            raise


def prepare(raw, inputs):
    if raw is None:
        fetch.fetch(inputs)
        raw = inputs
    elif all((raw / file).is_file() for file in fetch.ROAD):
        for file in fetch.ROAD:
            shutil.copyfile(raw / file, inputs / file)

    pbf = next((raw / file for file in (fetch.PBF, "taiwan-latest.osm.pbf")
                if (raw / file).is_file()), None)
    if pbf:
        checksum = pbf.with_suffix(".pbf.md5")
        target = inputs / "osm.json"
        try:
            if checksum.exists():
                fetch.verify(pbf, checksum)
            subprocess.run([sys.executable, HERE / "extract.py", pbf, target], check=True)
        except (OSError, ValueError, subprocess.CalledProcessError):
            target.unlink(missing_ok=True)
            print("無法讀取地圖來源")
    elif (raw / "osm.json").is_file():
        shutil.copyfile(raw / "osm.json", inputs / "osm.json")


def update(work, raw=None, published=PUBLIC):
    work.mkdir(parents=True, exist_ok=True)
    report = work / "report.md"
    step = "讀取來源"
    try:
        with TemporaryDirectory(dir=work, ignore_cleanup_errors=True) as tmp:
            inputs, new = Path(tmp) / "raw", Path(tmp) / "new"
            inputs.mkdir()
            new.mkdir()
            prepare(raw, inputs)
            step = "建立資料庫"
            # Empty date keeps the source timestamp for stores and today for roads.
            subprocess.run([sys.executable, HERE / "build.py", inputs, new, "", published], check=True)
            step = "檢查地點與版本"
            code, changed = check.check(published, new, report)
            if code == 0:
                step = "替換檔案"
                publish(new, published, changed)
            return code
    except Exception as error:
        message = f"# 店家資料更新\n\n**{step}失敗，未發布更新。**（{type(error).__name__}）\n"
        report.write_text(message)
        print(message)
        return 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("work", type=Path)
    parser.add_argument("--raw", type=Path)
    parser.add_argument("--published", type=Path, default=PUBLIC)
    sys.exit(update(**vars(parser.parse_args())))
