from __future__ import annotations

import html
import itertools
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import List, Optional, Tuple

import requests
from requests.adapters import HTTPAdapter

from .config import EngineSettings
from .srt_utils import SubtitleSegment

SUPPORTED_LANGUAGES = {
    "auto": "Auto Detect",
    "zh-CN": "Chinese (Simplified / Mandarin)",
    "zh-TW": "Chinese (Traditional)",
    "yue": "Chinese (Cantonese)",
    "en": "English",
    "vi": "Vietnamese (Tiếng Việt)",
    "km": "Khmer (ភាសាខ្មែរ)",
    "ja": "Japanese (日本語)",
    "ko": "Korean (한국어)",
    "fr": "French (Français)",
    "es": "Spanish (Español)",
    "de": "German (Deutsch)",
    "id": "Indonesian",
    "ms": "Malay",
    "lo": "Lao (ລາວ)",
}


def _parse_keys(raw: str) -> List[str]:
    if not raw:
        return []
    parts = re.split(r"[\n,;]+", raw)
    return [p.strip() for p in parts if p.strip()]



_FREE_RATE_LOCK = threading.Lock()
_FREE_LAST_CALL = {"google": 0.0, "mymemory": 0.0}


def _throttle_free(name: str, min_gap_sec: float = 0.45) -> None:
    with _FREE_RATE_LOCK:
        now = time.monotonic()
        last = _FREE_LAST_CALL.get(name, 0.0)
        wait = (last + min_gap_sec) - now
        if wait > 0:
            time.sleep(wait)
        _FREE_LAST_CALL[name] = time.monotonic()


class CloudTranslator:
    """
    100% Free & Multi-Key Rotating Online Translation Client.
    - Uses Google Translate Free (translate.googleapis.com) + MyMemory Free failover
      with zero API key required.
    - Supports all Chinese varieties (Simplified, Traditional, Cantonese), English,
      Vietnamese, Khmer, Japanese, Korean, and more (no Thai).
    - Also supports optional API key pools (Google Cloud, Gemini, OpenAI, DeepL).
    """

    V2_ENDPOINT = "https://translation.googleapis.com/language/translate/v2"
    FREE_ENDPOINT = "https://translate.googleapis.com/translate_a/single"
    MYMEMORY_ENDPOINT = "https://api.mymemory.translated.net/get"

    def __init__(self, settings: EngineSettings) -> None:
        self.settings = settings
        self._v2_client = None
        self._lock = threading.Lock()
        self._rr_counter = itertools.count()
        self._local = threading.local()

    def _get_session(self) -> requests.Session:
        sess = getattr(self._local, "session", None)
        if sess is None:
            sess = requests.Session()
            adapter = HTTPAdapter(pool_connections=16, pool_maxsize=16)
            sess.mount("https://", adapter)
            sess.mount("http://", adapter)
            self._local.session = sess
        return sess

    def _get_service_account_client(self):
        creds_path = self.settings.google_credentials_path or os.environ.get(
            "GOOGLE_APPLICATION_CREDENTIALS", ""
        )
        if not creds_path:
            return None
        if self._v2_client is None:
            from google.cloud import translate_v2 as translate  # type: ignore
            if creds_path and os.path.exists(creds_path):
                os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = creds_path
            self._v2_client = translate.Client()
        return self._v2_client

    @staticmethod
    def _normalize_lang(code: str) -> Optional[str]:
        if not code or code == "auto":
            return None
        if code == "zh":
            return "zh-CN"
        return code

    def _build_provider_pool(self) -> List[Tuple[str, str]]:
        pool: List[Tuple[str, str]] = []
        g_keys = _parse_keys(self.settings.google_translate_api_key or os.environ.get("GOOGLE_TRANSLATE_API_KEY", ""))
        gem_keys = _parse_keys(self.settings.gemini_api_keys or os.environ.get("GEMINI_API_KEY", ""))
        oai_keys = _parse_keys(self.settings.openai_api_keys or os.environ.get("OPENAI_API_KEY", ""))
        dl_keys = _parse_keys(self.settings.deepl_api_keys or os.environ.get("DEEPL_API_KEY", ""))

        pref = self.settings.translation_provider
        groups = {
            "google_translate": [("google_translate", k) for k in g_keys],
            "gemini": [("gemini", k) for k in gem_keys],
            "openai": [("openai", k) for k in oai_keys],
            "deepl": [("deepl", k) for k in dl_keys],
        }
        order = ["google_translate", "gemini", "openai", "deepl"]
        if pref in order:
            order.remove(pref)
            order.insert(0, pref)

        for p in order:
            pool.extend(groups[p])

        if not pool and self._get_service_account_client() is not None:
            pool.append(("google_sa", "service_account"))

        # 100% Free Unlimited online endpoints
        groq_keys = _parse_keys(getattr(self.settings, "groq_api_keys", "") or os.environ.get("GROQ_API_KEY", ""))
        for gk in groq_keys:
            pool.append(("groq_llm", gk))
        pool.append(("bing_free", "free"))
        pool.append(("lingva_free", "free"))
        pool.append(("mymemory_free", "free"))
        return pool

    @staticmethod
    def _infer_dominant_source_lang(segments: List[SubtitleSegment]) -> Optional[str]:
        sample = " ".join(s.text for s in segments[:40] if s.text)
        if not sample:
            return None
        kana = sum(1 for c in sample if ("\u3040" <= c <= "\u30ff"))
        hangul = sum(1 for c in sample if ("\uac00" <= c <= "\ud7af"))
        cjk = sum(1 for c in sample if ("\u4e00" <= c <= "\u9fff"))
        latin = sum(1 for c in sample if ("a" <= c.lower() <= "z"))
        if kana >= 3:
            return "ja"
        if hangul >= 3:
            return "ko"
        if cjk >= max(4, latin):
            return "zh-CN"
        return None

    @staticmethod
    def _clean_source_text(text: str) -> str:
        t = (text or "").replace("\n", " ").strip()
        # Remove stray spaces between CJK characters so translator reads whole words
        t = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", t)
        return t

    def translate_segments(
        self,
        segments: List[SubtitleSegment],
        source_lang: str,
        target_lang: str,
        batch_size: int = 18,
    ) -> List[SubtitleSegment]:
        if not segments:
            return segments

        norm_src = self._normalize_lang(source_lang)
        if not norm_src:
            norm_src = self._infer_dominant_source_lang(segments)
        norm_tgt = self._normalize_lang(target_lang) or "km"
        if norm_src and norm_src == norm_tgt:
            for seg in segments:
                seg.translated_text = seg.text
            return segments

        real_segments = [s for s in segments if (s.text or "").strip() not in ("", "\u200b")]
        for s in segments:
            if (s.text or "").strip() in ("", "\u200b"):
                s.translated_text = "\u200b" if "\u200b" in (s.text or "") else ""

        if not real_segments:
            return segments

        pool = self._build_provider_pool()
        batches = [real_segments[i : i + batch_size] for i in range(0, len(real_segments), batch_size)]

        def _do_batch(batch: List[SubtitleSegment]) -> List[str]:
            texts = [self._clean_source_text(s.text) for s in batch]
            return self._translate_with_rotation(texts, norm_src, norm_tgt, pool)

        if len(batches) <= 1:
            results = [_do_batch(batches[0])]
        else:
            workers = min(2, len(batches))
            with ThreadPoolExecutor(max_workers=workers) as ex:
                results = list(ex.map(_do_batch, batches))

        for batch, translated in zip(batches, results):
            for seg, tr in zip(batch, translated):
                seg.translated_text = html.unescape(tr).strip()

        return segments

    def _translate_with_rotation(
        self,
        texts: List[str],
        source_lang: Optional[str],
        target_lang: str,
        pool: List[Tuple[str, str]],
    ) -> List[str]:
        paid_pool = [p for p in pool if not p[0].endswith("_free")]
        free_pool = [p for p in pool if p[0].endswith("_free")]
        if paid_pool:
            with self._lock:
                start_idx = next(self._rr_counter) % len(paid_pool)
            ordered = paid_pool[start_idx:] + paid_pool[:start_idx] + free_pool
        else:
            ordered = free_pool

        errors: List[str] = []
        for provider, key in ordered:
            try:
                if provider == "google_translate":
                    return self._call_google_v2(texts, source_lang, target_lang, key)
                if provider == "google_sa":
                    return self._call_google_sa(texts, source_lang, target_lang)
                if provider == "gemini":
                    return self._call_gemini(texts, target_lang, key)
                if provider == "groq_llm":
                    return self._call_groq_llm(texts, target_lang, key)
                if provider == "openai":
                    return self._call_openai(texts, target_lang, key)
                if provider == "deepl":
                    if (target_lang or "").lower().startswith("km"):
                        continue
                    return self._call_deepl(texts, target_lang, key)
                if provider == "bing_free":
                    return self._call_bing_free(texts, source_lang, target_lang)
                if provider == "lingva_free":
                    return self._call_lingva_free(texts, source_lang, target_lang)
                if provider == "mymemory_free":
                    return self._call_mymemory_free(texts, source_lang, target_lang)
            except Exception as exc:
                errors.append(f"{provider}: {exc}")
                time.sleep(0.05)

        raise RuntimeError("Translation failed: " + " | ".join(errors[-3:]))


    def _call_groq_llm(self, texts: List[str], target_lang: str, api_key: str) -> List[str]:
        if not texts:
            return []
        lang_name = {
            "km": "Khmer (ភាសាខ្មែរ)",
            "en": "English",
            "zh-CN": "Simplified Chinese",
            "zh-TW": "Traditional Chinese",
            "vi": "Vietnamese",
            "ko": "Korean",
            "ja": "Japanese",
            "fr": "French",
        }.get(target_lang, target_lang)
        payload_lines = [{"i": i, "t": t} for i, t in enumerate(texts)]
        sys_prompt = (
            f"Translate every subtitle line accurately and naturally into {lang_name}. "
            f"Return ONLY a JSON object with key 'lines' containing EXACTLY {len(texts)} objects "
            f"with integer 'i' from 0 to {len(texts) - 1} and translated string 't'. "
            "Do NOT add extra lines, explanations, or merge/split lines. Preserve tone and names."
        )
        sess = self._get_session()
        default_models = (
            "openai/gpt-oss-120b",
            "openai/gpt-oss-20b",
            "qwen/qwen3-32b",
            "meta-llama/llama-4-scout-17b-16e-instruct",
            "meta-llama/llama-4-maverick-17b-128e-instruct",
        )
        bad_tokens = ("whisper", "tts", "guard", "orpheus", "allam", "embed", "compound", "safeguard", "prompt", "vision")
        cached = [m for m in (getattr(self, "_groq_model_cache", None) or []) if not any(bt in m.lower() for bt in bad_tokens)]
        candidates = list(dict.fromkeys(cached + list(default_models)))
        last_err = ""
        r = None
        used_404 = False
        for model_name in candidates:
            r = sess.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={
                    "model": model_name,
                    "temperature": 0.2,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": sys_prompt},
                        {"role": "user", "content": json.dumps({"lines": payload_lines}, ensure_ascii=False)},
                    ],
                },
                timeout=35,
            )
            if r.status_code == 200:
                self._groq_model_cache = [model_name] + [m for m in candidates if m != model_name]
                break
            last_err = f"HTTP {r.status_code} ({model_name})"
            if r.status_code == 404:
                used_404 = True
            elif r.status_code == 429:
                try:
                    ra = float(r.headers.get("Retry-After") or 2.0)
                except Exception:
                    ra = 2.0
                time.sleep(max(1.2, min(ra, 6.0)))
            elif r.status_code in (401, 403):
                raise RuntimeError(f"Groq {last_err}")
        # Dynamic fallback: ask Groq which multilingual chat models are live right now
        if (r is None or r.status_code != 200) and used_404:
            try:
                mr = sess.get(
                    "https://api.groq.com/openai/v1/models",
                    headers={"Authorization": f"Bearer {api_key}"},
                    timeout=15,
                )
                if mr.status_code == 200:
                    pref_order = ("gpt-oss-120b", "gpt-oss-20b", "qwen3", "llama-4", "llama-3.3", "gemma2", "llama")
                    live = []
                    for m in (mr.json().get("data") or []):
                        mid = str(m.get("id") or "").strip()
                        low = mid.lower()
                        if not mid or mid in candidates or any(bt in low for bt in bad_tokens):
                            continue
                        live.append(mid)
                    live.sort(key=lambda mid: next((idx for idx, tok in enumerate(pref_order) if tok in mid.lower()), 99))
                    for model_name in live[:5]:
                        r = sess.post(
                            "https://api.groq.com/openai/v1/chat/completions",
                            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                            json={
                                "model": model_name,
                                "temperature": 0.2,
                                "response_format": {"type": "json_object"},
                                "messages": [
                                    {"role": "system", "content": sys_prompt},
                                    {"role": "user", "content": json.dumps({"lines": payload_lines}, ensure_ascii=False)},
                                ],
                            },
                            timeout=35,
                        )
                        if r.status_code == 200:
                            self._groq_model_cache = [model_name] + [m for m in candidates if m != model_name]
                            break
                        last_err = f"HTTP {r.status_code} ({model_name})"
            except Exception:
                pass
        if r is None or r.status_code != 200:
            raise RuntimeError(f"Groq {last_err}")
        content = r.json()["choices"][0]["message"]["content"]
        parsed = json.loads(content)
        raw_items = parsed.get("lines") if isinstance(parsed, dict) else (parsed if isinstance(parsed, list) else [])
        out_map = {}
        for item in raw_items or []:
            if isinstance(item, dict) and "i" in item:
                try:
                    idx = int(item["i"])
                except Exception:
                    continue
                if 0 <= idx < len(texts) and idx not in out_map:
                    out_map[idx] = str(item.get("t") or "").strip()
        # Accept valid subset if model ignored 'i' but returned exact count
        if len(out_map) != len(texts) and isinstance(raw_items, list) and len(raw_items) == len(texts):
            out_map = {
                idx: str(it.get("t") if isinstance(it, dict) else it or "").strip()
                for idx, it in enumerate(raw_items)
            }
        if not all(i in out_map for i in range(len(texts))):
            raise RuntimeError(f"Groq returned {len(out_map)}/{len(texts)} lines")
        return [out_map[i] for i in range(len(texts))]

    def _get_bing_token(self) -> str:
        now = time.time()
        tok = getattr(self, "_bing_token", "")
        exp = float(getattr(self, "_bing_token_exp", 0.0))
        if tok and now < exp:
            return tok
        sess = self._get_session()
        r = sess.get(
            "https://edge.microsoft.com/translate/auth",
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Edg/131.0.0.0"},
            timeout=15,
        )
        if r.status_code != 200 or not r.text.strip():
            raise RuntimeError(f"Bing auth HTTP {r.status_code}")
        self._bing_token = r.text.strip()
        self._bing_token_exp = now + 420.0
        return self._bing_token

    def _call_bing_free(
        self, texts: List[str], source_lang: Optional[str], target_lang: str
    ) -> List[str]:
        if not texts:
            return []
        lang_map = {"zh-CN": "zh-Hans", "zh-TW": "zh-Hant", "zh": "zh-Hans"}
        tgt = lang_map.get(target_lang, target_lang)
        params = {"api-version": "3.0", "to": tgt}
        if source_lang and source_lang != "auto":
            params["from"] = lang_map.get(source_lang, source_lang)
        _throttle_free(0.25)
        token = self._get_bing_token()
        sess = self._get_session()
        body = [{"Text": t} for t in texts]
        r = sess.post(
            "https://api-edge.cognitive.microsofttranslator.com/translate",
            params=params,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Edg/131.0.0.0",
            },
            json=body,
            timeout=25,
        )
        if r.status_code == 401:
            self._bing_token_exp = 0.0
            token = self._get_bing_token()
            r = sess.post(
                "https://api-edge.cognitive.microsofttranslator.com/translate",
                params=params,
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json=body,
                timeout=25,
            )
        if r.status_code != 200:
            raise RuntimeError(f"Bing Translate HTTP {r.status_code}")
        data = r.json()
        if not isinstance(data, list) or len(data) != len(texts):
            raise RuntimeError("Bing Translate returned mismatched count")
        out = []
        for item in data:
            trs = item.get("translations") or []
            out.append(str(trs[0].get("text") or "").strip() if trs else "")
        return out

    def _call_lingva_free(
        self, texts: List[str], source_lang: Optional[str], target_lang: str
    ) -> List[str]:
        if not texts:
            return []
        from urllib.parse import quote
        sl = source_lang or "auto"
        instances = [
            "https://lingva.ml",
            "https://translate.plausibility.cloud",
            "https://lingva.lunar.icu",
            "https://lingva.garudalinux.org",
            "https://translate.jae.fi",
        ]
        sep = "\n@@SEP@@\n"
        joined = sep.join(texts)
        sess = self._get_session()
        last_err = ""
        for base in instances:
            try:
                _throttle_free(0.35)
                url = f"{base}/api/v1/{quote(sl)}/{quote(target_lang)}/{quote(joined, safe='')}"
                r = sess.get(url, timeout=18)
                if r.status_code != 200:
                    last_err = f"{base} HTTP {r.status_code}"
                    continue
                tr_text = str((r.json() or {}).get("translation") or "")
                parts = [p.strip() for p in re.split(r"\s*@@\s*SEP\s*@@\s*", tr_text)]
                if len(parts) == len(texts):
                    return parts
                last_err = f"{base} count mismatch ({len(parts)}/{len(texts)})"
            except Exception as exc:
                last_err = f"{base}: {exc}"
        raise RuntimeError(f"Lingva failed ({last_err})")

    def _call_google_free(
        self, texts: List[str], source_lang: Optional[str], target_lang: str
    ) -> List[str]:
        if not texts:
            return []
        sl = source_lang or "auto"
        sess = self._get_session()
        endpoints = [
            (self.FREE_ENDPOINT, {"client": "gtx", "sl": sl, "tl": target_lang, "dt": "t"}),
            ("https://translate.googleapis.com/translate_a/single", {"client": "dict-chrome-ex", "sl": sl, "tl": target_lang, "dt": "t"}),
        ]

        if len(texts) == 1:
            last_code = 0
            for attempt in range(2):
                for ep_url, ep_params in endpoints:
                    _throttle_free("google", 0.45)
                    r = sess.post(ep_url, params=ep_params, data={"q": texts[0]}, timeout=20)
                    last_code = r.status_code
                    if r.status_code == 200:
                        d = r.json()
                        return ["".join(part[0] for part in d[0] if part and part[0]).strip()]
                    if r.status_code == 429:
                        time.sleep(1.2 * (attempt + 1))
                        continue
            raise RuntimeError(f"Free Google Translate HTTP {last_code}")

        sep = "\n###\n"
        joined = sep.join(t.replace("\n", " ") for t in texts)
        last_code = 0
        for attempt in range(2):
            for ep_url, ep_params in endpoints:
                _throttle_free("google", 0.45)
                resp = sess.post(ep_url, params=ep_params, data={"q": joined}, timeout=25)
                last_code = resp.status_code
                if resp.status_code == 200:
                    data = resp.json()
                    full_tr = "".join(part[0] for part in data[0] if part and part[0])
                    parts = [p.strip() for p in re.split(r"\s*###\s*", full_tr)]
                    if len(parts) == len(texts):
                        return parts
                    mid = len(texts) // 2
                    return self._call_google_free(texts[:mid], source_lang, target_lang) + self._call_google_free(
                        texts[mid:], source_lang, target_lang
                    )
                if resp.status_code == 429:
                    time.sleep(1.2 * (attempt + 1))
                    continue

        raise RuntimeError(f"Free Google Translate HTTP {last_code}")

    def _call_mymemory_free(
        self, texts: List[str], source_lang: Optional[str], target_lang: str
    ) -> List[str]:
        sl = (source_lang or "zh-CN").split("-")[0]
        tl = target_lang.split("-")[0]
        out: List[str] = []
        for t in texts:
            r = requests.get(
                self.MYMEMORY_ENDPOINT,
                params={"q": t, "langpair": f"{sl}|{tl}"},
                timeout=20,
            )
            if r.status_code != 200:
                raise RuntimeError(f"MyMemory HTTP {r.status_code}")
            tr = r.json().get("responseData", {}).get("translatedText", "")
            if not tr:
                raise RuntimeError("MyMemory returned empty translation")
            out.append(tr.strip())
        return out

    def _call_google_v2(
        self, texts: List[str], source_lang: Optional[str], target_lang: str, api_key: str
    ) -> List[str]:
        payload: dict = {"q": texts, "target": target_lang, "format": "text"}
        if source_lang:
            payload["source"] = source_lang
        resp = requests.post(self.V2_ENDPOINT, params={"key": api_key}, json=payload, timeout=30)
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
        return [t["translatedText"] for t in resp.json()["data"]["translations"]]

    def _call_google_sa(
        self, texts: List[str], source_lang: Optional[str], target_lang: str
    ) -> List[str]:
        client = self._get_service_account_client()
        kwargs = {"target_language": target_lang, "format_": "text"}
        if source_lang:
            kwargs["source_language"] = source_lang
        res = client.translate(texts, **kwargs)
        return [r["translatedText"] for r in res]

    def _call_gemini(self, texts: List[str], target_lang: str, api_key: str) -> List[str]:
        prompt = (
            f"You are a professional movie/drama subtitle translator. "
            f"Translate each line in this dialogue sequence naturally into {target_lang} "
            f"(use natural conversational phrasing, keep character names and pronouns consistent across lines, avoid stiff literal translation). "
            f"Return ONLY a JSON array of strings with the exact same length ({len(texts)}).\n"
            f"Input:\n{json.dumps(texts, ensure_ascii=False)}"
        )
        gemini_models = list(
            getattr(self, "_gemini_model_cache", None)
            or ("gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-flash-latest", "gemini-2.0-flash")
        )
        resp = None
        last_err = ""
        for gmodel in gemini_models:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{gmodel}:generateContent?key={api_key}"
            resp = requests.post(
                url,
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1},
                },
                timeout=45,
            )
            if resp.status_code == 200:
                self._gemini_model_cache = [gmodel] + [m for m in gemini_models if m != gmodel]
                break
            last_err = f"HTTP {resp.status_code} ({gmodel}): {resp.text[:160]}"
            if resp.status_code in (401, 403):
                raise RuntimeError(last_err)
        if resp is None or resp.status_code != 200:
            raise RuntimeError(last_err or "Gemini request failed")
        raw_text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
        arr = json.loads(raw_text)
        if not isinstance(arr, list) or len(arr) != len(texts):
            raise RuntimeError("Gemini returned mismatched segment count")
        return [str(x) for x in arr]

    def _call_openai(self, texts: List[str], target_lang: str, api_key: str) -> List[str]:
        prompt = (
            f"You are a professional movie/drama subtitle translator. "
            f"Translate each line in this dialogue sequence naturally into {target_lang} "
            f"(natural conversational phrasing, consistent pronouns and names). "
            f"Return ONLY a JSON object {{\"translations\": [...]}} with exact length {len(texts)}.\n"
            f"{json.dumps(texts, ensure_ascii=False)}"
        )
        resp = requests.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "model": "gpt-4o-mini",
                "response_format": {"type": "json_object"},
                "temperature": 0.1,
                "messages": [{"role": "user", "content": prompt}],
            },
            timeout=45,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
        obj = json.loads(resp.json()["choices"][0]["message"]["content"])
        arr = obj.get("translations", [])
        if len(arr) != len(texts):
            raise RuntimeError("OpenAI returned mismatched segment count")
        return [str(x) for x in arr]

    def _call_deepl(self, texts: List[str], target_lang: str, api_key: str) -> List[str]:
        endpoint = (
            "https://api-free.deepl.com/v2/translate"
            if api_key.endswith(":fx")
            else "https://api.deepl.com/v2/translate"
        )
        resp = requests.post(
            endpoint,
            headers={"Authorization": f"DeepL-Auth-Key {api_key}"},
            json={"text": texts, "target_lang": target_lang.split("-")[0].upper()},
            timeout=30,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
        return [t["text"] for t in resp.json()["translations"]]
