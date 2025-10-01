import json
import os
from dataclasses import dataclass
from typing import Dict, Iterable, List, Tuple


@dataclass
class FileInfo:
    path: str
    size: int
    mtime: float


def build_file_index(paths: Iterable[str]) -> Dict[str, FileInfo]:
    index: Dict[str, FileInfo] = {}
    for p in paths:
        try:
            st = os.stat(p)
        except FileNotFoundError:
            continue
        index[p] = FileInfo(path=p, size=st.st_size, mtime=st.st_mtime)
    return index


def load_index(path: str) -> Dict[str, FileInfo]:
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        return {k: FileInfo(**v) for k, v in raw.items()}
    except Exception:
        return {}


def save_index(path: str, index: Dict[str, FileInfo]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    serializable = {k: {"path": v.path, "size": v.size, "mtime": v.mtime} for k, v in index.items()}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(serializable, f, ensure_ascii=False, indent=2)


def diff_indices(old: Dict[str, FileInfo], new: Dict[str, FileInfo]) -> Tuple[List[str], List[str]]:
    changed: List[str] = []
    unchanged: List[str] = []
    for path, info in new.items():
        old_info = old.get(path)
        if old_info is None or old_info.size != info.size or old_info.mtime != info.mtime:
            changed.append(path)
        else:
            unchanged.append(path)
    return changed, unchanged


