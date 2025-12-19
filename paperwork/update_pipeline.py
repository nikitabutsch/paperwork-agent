"""Core paperwork update pipeline orchestration."""

from __future__ import annotations

import os
from typing import Any, Dict, Iterable, List, Optional, Tuple
from dataclasses import dataclass
import json
import shutil
import subprocess

from .utils import EVENTS_FILENAME, INDEX_FILENAME, JsonlEventLogger
from .exclusions import load_exclusion_rules, match_rule
from .summary import write_folder_profile_stub, write_identity_profile_stub
from .security import SafeStore, SafeError, ensure_safe, load_safe, load_suppressors, redact
from .summary import write_summary_from_text, build_summary, write_summary_json


def iter_pdfs(root: str) -> Iterable[str]:
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            if name.lower().endswith(".pdf"):
                yield os.path.join(dirpath, name)


def _relative_to(path: str, root: str) -> str:
    return os.path.relpath(path, root)


def _prompt_path() -> str:
    return os.path.join(os.path.dirname(os.path.dirname(__file__)), "prompts", "summaries_prompt.txt")


# --- Change Detection ---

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


class UpdatePipeline:
    def __init__(self, repo_root: str, cfg: Dict[str, Any], flags: Dict[str, Any]) -> None:
        self.repo_root = repo_root
        self.cfg = cfg
        self.flags = flags
        self.data_dir = cfg["data_dir"]
        self.derived_dir = cfg["derived_dir"]
        self.exclusion_rules = load_exclusion_rules(repo_root)

        os.makedirs(self.derived_dir, exist_ok=True)
        index_path = os.path.join(self.derived_dir, INDEX_FILENAME)
        events_path = os.path.join(self.derived_dir, EVENTS_FILENAME)
        self.index_path = index_path
        self.events_path = events_path
        self.logger = JsonlEventLogger(events_path)

    def run(self) -> None:
        changed, new_index = self._collect_work_items()
        
        # Apply file filter if present
        file_filter = self.flags.get("file_filter")
        if file_filter:
            # Normalize filter path to be relative to data_dir if possible, or just match end
            # If user passes "data/foo/bar.pdf", we want to match "foo/bar.pdf" or absolute path
            abs_filter = os.path.abspath(file_filter)
            filtered_changed = []
            for src in changed:
                if os.path.abspath(src) == abs_filter or src.endswith(file_filter):
                    filtered_changed.append(src)
            
            if not filtered_changed:
                # If we are filtering, we might want to force reprocess even if not changed?
                # Let's assume if user asks for a specific file, they want it processed.
                # So we check all PDFs again.
                all_pdfs = list(iter_pdfs(self.data_dir))
                for src in all_pdfs:
                    if os.path.abspath(src) == abs_filter or src.endswith(file_filter):
                        filtered_changed.append(src)
                
                # Deduplicate
                filtered_changed = list(set(filtered_changed))
                
                if not filtered_changed:
                     print(f"paperwork update: File '{file_filter}' not found in data directory.")
                     return
            
            changed = filtered_changed
            print(f"paperwork update: Filtered to {len(changed)} document(s).")

        if not changed:
            print("paperwork update: No new or modified PDFs detected.")
            write_identity_profile_stub(os.path.join(self.derived_dir, "profiles", "identity.json"))
            save_index(self.index_path, new_index)
            return

        print(f"paperwork update: Processing {len(changed)} document(s)...")
        ocr_provider = OcrProvider(self.cfg.get("ocr_provider", "stub"))
        privacy_enabled = self.flags.get("privacy", True)
        safe_data: Dict[str, Any] = {"meta": {}, "facts": []}
        suppressors: Dict[str, Any] = {}
        if privacy_enabled:
            safe_path = ensure_safe(self.derived_dir)
            safe_data = load_safe(safe_path)
            suppressors = load_suppressors(self.repo_root)
            safe_store = SafeStore.from_data(safe_data)
        else:
            safe_store = SafeStore.from_repo(self.repo_root)

        limit = self._limit_from_env()
        processed = 0
        for index, src in enumerate(changed, start=1):
            rel = _relative_to(src, self.data_dir)
            print(f"[{index}/{len(changed)}] {rel}", flush=True)
            document = self._build_document_paths(src, rel)

            ocr_provider.make_searchable_pdf(src, document.ocr_pdf)
            # Extract text from the OCR'd PDF, not the original source
            extract_text(document.ocr_pdf, document.text_path, provider=self.cfg.get("text_provider", "stub"))

            raw_text = self._read_text(document.text_path)
            page_count = raw_text.count("\f") + 1 if raw_text else 0
            redacted_text = self._redact_text(rel, raw_text, safe_data, suppressors, privacy_enabled)

            matched_rule = match_rule(rel, self.exclusion_rules)
            # If the user explicitly requested this file, ignore exclusion rules
            if self.flags.get("file_filter"):
                if matched_rule:
                    print(f"paperwork update: Ignoring exclusion rule for explicitly requested file: {rel}")
                matched_rule = None

            if matched_rule:
                self._write_stub(document, redacted_text, matched_rule)
            else:
                self._generate_summary(document, redacted_text, page_count, safe_store)

            write_folder_profile_stub(document.category, document.profile_json)
            self.logger.append({
                "event": "processed",
                "source": rel,
                "outputs": document.outputs_for_log(self.derived_dir),
            })

            processed += 1
            if limit is not None and processed >= limit:
                break

        write_identity_profile_stub(os.path.join(self.derived_dir, "profiles", "identity.json"))
        save_index(self.index_path, new_index)
        print("paperwork update: Complete.")

    def _collect_work_items(self) -> Tuple[List[str], Dict[str, Any]]:
        old_index = load_index(self.index_path)
        pdfs: List[str] = list(iter_pdfs(self.data_dir))
        new_index = build_file_index(pdfs)
        if self.flags.get("reprocess_all"):
            print(f"paperwork update: Reprocessing all {len(pdfs)} document(s).")
            return pdfs, new_index
        changed, _unchanged = diff_indices(old_index, new_index)
        return changed, new_index

    def _limit_from_env(self) -> Optional[int]:
        limit_env = os.environ.get("PAPERWORK_LIMIT")
        try:
            return int(limit_env) if limit_env else None
        except ValueError:
            return None

    def _build_document_paths(self, src: str, rel: str) -> "DocumentArtifacts":
        ocr_pdf = os.path.join(self.derived_dir, "ocr", rel)
        text_txt = os.path.join(self.derived_dir, "text", os.path.splitext(rel)[0] + ".txt")
        summary_json = os.path.join(self.derived_dir, "summaries", os.path.splitext(rel)[0] + ".json")
        category = rel.split(os.sep)[0]
        profile_json = os.path.join(self.derived_dir, "profiles", f"{category}.json")
        return DocumentArtifacts(
            source=src,
            rel_path=rel,
            category=category,
            ocr_pdf=ocr_pdf,
            text_path=text_txt,
            summary_json=summary_json,
            profile_json=profile_json,
        )

    def _read_text(self, path: str) -> str:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                return handle.read()
        except FileNotFoundError:
            return ""

    def _redact_text(
        self,
        rel: str,
        raw_text: str,
        safe_data: Dict[str, Any],
        suppressors: Dict[str, Any],
        privacy_enabled: bool,
    ) -> str:
        if not privacy_enabled:
            return raw_text
        try:
            redacted_text, _applied, _details = redact(raw_text, safe_data, suppressors)
            return redacted_text
        except SafeError as leak_error:
            raise RuntimeError(f"Redaction failed for {rel}: {leak_error}") from leak_error

    def _write_stub(self, document: "DocumentArtifacts", text: str, rule: Any) -> None:
        write_summary_from_text(
            src_pdf=document.source,
            text_path=document.text_path,
            dst_json=document.summary_json,
            text_provider=self.cfg.get("text_provider", "stub"),
            text_override=text,
        )
        self.logger.append(
            {
                "event": "summary_skipped",
                "source": document.rel_path,
                "rule": {
                    "source": getattr(rule, "source", ""),
                    "kind": getattr(rule, "kind", ""),
                    "pattern": getattr(rule, "pattern", ""),
                    "description": getattr(rule, "description", ""),
                },
            }
        )

    def _generate_summary(self, document: "DocumentArtifacts", text: str, page_count: int, safe_store: SafeStore) -> None:
        model = os.environ.get("OPENAI_MODEL", os.environ.get("OPENAI_SUMMARY_MODEL", "gpt-4o-mini"))
        base_url = os.environ.get("OPENAI_BASE_URL")
        api_key = os.environ.get("OPENAI_API_KEY")
        try:
            payload, tokens_sent = build_summary(
                doc_id=os.path.splitext(document.rel_path)[0],
                category=document.category,
                pages=page_count,
                ocr_provider=self.cfg.get("ocr_provider"),
                text_path=document.text_path,
                model=model,
                base_url=base_url,
                api_key=api_key,
                prompt_path=_prompt_path(),
                safe_store=safe_store,
                text_override=text,
            )
            write_summary_json(document.summary_json, payload)
            dynamic_count = len(payload.get("summary", {}).get("context", {}).get("dynamic", []))
            sensitive = payload.get("summary", {}).get("sensitive", {})
            sensitive_found = any((sensitive.get(k) or {}).get("value") for k in ["iban", "tax_id", "email", "phone"])  # type: ignore
            self.logger.append(
                {
                    "event": "summary_generated",
                    "source": document.rel_path,
                    "provider": "openai",
                    "dynamic_count": int(dynamic_count),
                    "sensitive_found": bool(sensitive_found),
                    "tokens_sent": int(tokens_sent),
                }
            )
        except Exception as exc:  # noqa: BLE001
            print(f"Summary generation failed for {document.rel_path}: {exc}")
            write_summary_from_text(
                src_pdf=document.source,
                text_path=document.text_path,
                dst_json=document.summary_json,
                text_provider=self.cfg.get("text_provider", "stub"),
                text_override=text,
            )
            self.logger.append(
                {
                    "event": "summary_error",
                    "source": document.rel_path,
                    "provider": "openai",
                    "error": str(exc),
                }
            )


def run_update(repo_root: str, cfg: Dict[str, Any], flags: Dict[str, Any]) -> None:
    pipeline = UpdatePipeline(repo_root, cfg, flags)
    pipeline.run()


class DocumentArtifacts:
    def __init__(
        self,
        *,
        source: str,
        rel_path: str,
        category: str,
        ocr_pdf: str,
        text_path: str,
        summary_json: str,
        profile_json: str,
    ) -> None:
        self.source = source
        self.rel_path = rel_path
        self.category = category
        self.ocr_pdf = ocr_pdf
        self.text_path = text_path
        self.summary_json = summary_json
        self.profile_json = profile_json

    def outputs_for_log(self, derived_dir: str) -> Dict[str, str]:
        return {
            "ocr_pdf": os.path.relpath(self.ocr_pdf, derived_dir),
            "text": os.path.relpath(self.text_path, derived_dir),
            "summary": os.path.relpath(self.summary_json, derived_dir),
            "profile": os.path.relpath(self.profile_json, derived_dir),
        }


# --- Ingest ---

class OcrProvider:
    def __init__(self, name: str = "stub"):
        self.name = name

    def make_searchable_pdf(self, src_pdf: str, dst_pdf: str) -> Optional[str]:
        os.makedirs(os.path.dirname(dst_pdf), exist_ok=True)
        if self.name == "ocrmypdf" and shutil.which("ocrmypdf"):
            try:
                subprocess.run([
                    "ocrmypdf",
                    "--force-ocr",
                    "--output-type", "pdf",
                    src_pdf,
                    dst_pdf,
                ], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                return dst_pdf
            except subprocess.CalledProcessError:
                pass
        # Fallback stub: simple copy
        with open(src_pdf, "rb") as s, open(dst_pdf, "wb") as d:
            d.write(s.read())
        return dst_pdf


def extract_text(src_pdf: str, dst_txt: str, provider: str = "stub") -> str:
    os.makedirs(os.path.dirname(dst_txt), exist_ok=True)
    if provider == "pdftotext" and shutil.which("pdftotext"):
        try:
            subprocess.run(["pdftotext", "-layout", src_pdf, dst_txt], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            return dst_txt
        except subprocess.CalledProcessError:
            pass
    # Fallback stub
    with open(dst_txt, "w", encoding="utf-8") as f:
        f.write("[placeholder text extracted from %s]\n" % os.path.basename(src_pdf))
    return dst_txt
