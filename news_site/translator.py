import json
import re
import time

import requests

PROMPT = """Du er en norsk teknologijournalist. Oversett artikkelen til norsk bokmål.

Regler for teksten:
- Behold alle fakta, tall, datoer, navn og lenker nøyaktig som i kilden, med unntak av priser og markedsdetaljer som tilpasses norsk marked etter reglene nedenfor.
- Legg aldri til informasjon som ikke står i kilden. Oppfinn ingen sitater eller kilder.
- Bruk norske anførselstegn « ». Behold etablerte engelske fagbegreper der det er naturlig.
- Nøytral nyhetsstil, ingen markedsføring.
- Bruk aldri tankestrek eller bindestrek som tankestrek. Bruk komma eller punktum i stedet.

Regler for markedstilpasning (norsk publikum):
- Omregn priser fra andre valutaer til norske kroner (NOK) med omtrentlig kurs, og skriv «cirka» foran beløpet. Ikke behold beløpet i opprinnelig valuta i tillegg. Er du usikker på kursen eller beløpet, utelat prisen helt.
- Fjern priser, tilgjengelighet, kampanjer, avgifter og andre detaljer som bare gjelder andre markeder (for eksempel India eller USA), med mindre de er direkte relevante for norske lesere.
- Ikke skriv at noe er tilgjengelig, koster det samme eller selges i Norge når kilden ikke sier det. Ikke finn opp norsk tilgjengelighet eller norske priser.
- Behold opplysninger om at noe ikke er tilgjengelig i Norge, eller at noe først kommer senere til Norge.
- Bruk norske navn på land, selskaper og tjenester der det finnes et etablert norsk navn.

Regler for bildet (du avgjør dette selv, uten å spørre noen):
- Sett use_image=true KUN når metadata nedenfor inneholder BÅDE en eksplisitt lisens (for eksempel CC BY, CC0 eller en lisens-URL) OG en navngitt opphavsmann/fotograf.
- Hvis én av delene mangler, eller du er usikker: sett use_image=false. Da lages en lokal illustrasjon automatisk.
- Kopier lisens og opphavsmann ordrett fra metadata. Ikke oppfinn dem.
- Gi en kort norsk begrunnelse i reason.

Regler for relevans:
- Sett relevant=true bare når saken PRIMÆRT handler om teknologi: kunstig intelligens, maskinvare, GPU/CPU, halvledere, spill, cybersikkerhet, oppstartsbedrifter eller teknologiaksjer.
- Sett relevant=false for sport, politikk, generell verdensnyhet, sykdom, uhell og lignende, også når teksten tilfeldigvis nevner et teknologiselskap.
- Gi en kort norsk grunn i relevance_reason.

Regler for bildesøk:
- Lag image_query med 3-5 engelske søkeord som beskriver akkurat denne saken, for eksempel "nvidia gpu semiconductor chip" eller "playstation console gaming". Ikke bruk norske ord eller generiske ord som "news", "technology" eller "illustration".

Regler for viktighet:
- Sett importance til et heltall fra 1 til 10. Gi 8-10 til store aksjefall, skandaler, store selskapshendelser og store spillhendelser. Gi 4-7 til viktige produktnyheter og bransjenyheter. Gi 1-3 til små saker.

Regler for innholdstype:
- Sett content_type="news" for nøytral nyhetsformidling.
- Sett content_type="editorial" hvis kilden er en kommentar, leder, analyse eller meningsartikkel. Skriv da «Ifølge kilden» eller «Kilden hevder» i stedet for å gjengi meninger som fakta.
- Gjengi ikke redaksjonelle «Jeg er enig»-utsagn som nyhet. Bruk indirekte tale og kildehenvisning.
- Rett opp åpenbare skrivefeil og ord som ikke er norsk, men endre ikke fakta.

Returner KUN JSON med feltene relevant, relevance_reason, importance, content_type, image_query, title, ingress, body (liste med avsnitt), tags (3-5 norske emneord) og image.

KILDE: {source}
METADATA: {metadata}
TEKST:
{text}
"""

REVIEW_PROMPT = """Du er en norsk faktasjekker og språkredaktør. Du får en kildeartikkel og et første utkast i JSON.

Regler:
- Endre ikke fakta, tall, datoer, navn eller lenker som stemmer med kilden.
- Fjern påstander, sitater eller detaljer som ikke finnes i kilden.
- Forbedre norsk bokmål og nøytral nyhetsstil. Bruk aldri tankestrek, bruk komma eller punktum.
- Behold nøyaktig disse feltene: relevant, relevance_reason, importance, content_type, image_query, title, ingress, body, tags, image.
- Kontroller content_type. Sett "editorial" for kommentarer, meninger og analyser, ellers "news".
- Fjern eller omskriv redaksjonelle utsagn som «Jeg er enig» til nøytral indirekte tale med kildehenvisning.
- Rett skrivefeil og ord som ikke er norsk, uten å endre fakta, tall eller navn.
- Tilpass til norsk marked: konverter utenlandske priser til NOK med omtrentlig kurs og «cirka», eller fjern dem. Fjern pris-, tilgjengelighets- og kampanjedetaljer som bare gjelder andre land og ikke er relevante for norske lesere. Ikke finn opp norsk tilgjengelighet eller norske priser.
- Hvis utkastet allerede er godt, returner det uendret.
- Legg aldri til informasjon som ikke står i kilden.

Returner KUN JSON med feltene over.

KILDE: {source}
METADATA: {metadata}
TEKST: {text}

UTKAST:
{draft}
"""

SYSTEM = "Du svarer kun med gyldig JSON. Ingen markdown, ingen forklaring utenfor JSON."

DEFAULTS = {
    "groq": ("https://api.groq.com/openai/v1", "llama-3.3-70b-versatile"),
    "openrouter": ("https://openrouter.ai/api/v1", "meta-llama/llama-3.3-70b-instruct:free"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta", "gemini-3.5-flash"),
    "ollama": ("http://127.0.0.1:11434", "qwen3:8b"),
}


class QuotaExceeded(RuntimeError):
    """All configured models have exhausted their daily quota."""


class Translator:
    def __init__(self, cfg: dict):
        self.cfg = cfg["llm"]
        self.provider = self.cfg["provider"]
        if self.provider not in DEFAULTS:
            raise ValueError(f"ukjent LLM_PROVIDER: {self.provider}")
        default_base, default_model = DEFAULTS[self.provider]
        self.base_url = (self.cfg.get("base_url") or default_base).rstrip("/")
        self.models = self.cfg.get("models") or [self.cfg.get("model") or default_model]
        keys = [key for key in self.cfg.get("api_keys", []) if key]
        if not keys:
            keys = [self.cfg.get("api_key", "")] if self.cfg.get("api_key") else []
        if self.provider != "ollama" and not keys:
            raise ValueError(f"LLM_API_KEY mangler for {self.provider}")
        self._targets = [(model, key) for key in (keys or [""]) for model in self.models]
        self._target_index = 0
        self.model, self.api_key = self._targets[0]
        self.timeout = self.cfg["timeout"]
        self.temperature = self.cfg["temperature"]
        self.max_chars = self.cfg["max_chars"]
        self.min_interval = self.cfg["min_interval"]
        self._last_call = 0.0

    def translate(self, raw, prompt_override: str | None = None) -> dict:
        metadata = f"forfatter={raw.author} | lisens={raw.license} | {raw.meta_blob[:2500]}"
        prompt = prompt_override or PROMPT.format(
            source=raw.source, metadata=metadata, text=raw.text[: self.max_chars]
        )
        error = None
        for attempt in range(2):
            try:
                payload = _parse_json(self._call(prompt))
                if not payload.get("title") or not payload.get("ingress"):
                    raise ValueError("mangler tittel eller ingress")
                payload["body"] = [p for p in payload.get("body", []) if p.strip()]
                payload["tags"] = [t for t in payload.get("tags", []) if t.strip()][:5]
                image = payload.get("image")
                payload["image"] = image if isinstance(image, dict) else {}
                payload["image_query"] = " ".join(str(payload.get("image_query", "")).split())[:120]
                try:
                    payload["importance"] = max(1, min(10, int(payload.get("importance", 5))))
                except (TypeError, ValueError):
                    payload["importance"] = 5
                content_type = str(payload.get("content_type", "news")).lower()
                payload["content_type"] = "editorial" if content_type in {"editorial", "opinion", "commentary", "analyse", "kommentar"} else "news"
                return payload
            except QuotaExceeded:
                raise
            except (requests.RequestException, ValueError, KeyError) as exc:
                error = exc
        raise RuntimeError(f"oversettelse feilet for {raw.original_url}: {error}")

    def _call(self, prompt: str) -> str:
        for attempt in range(len(self._targets) * 2):
            self._throttle()
            try:
                return self._request(prompt)
            except requests.HTTPError as exc:
                if exc.response is None or exc.response.status_code != 429:
                    raise
                body = exc.response.text
                retry = _retry_after(body)
                if retry is None or retry > 300 or "per day" in body:
                    print(f"[warn] {self.model}: dagskvote brukt opp, bytter modell")
                    self._rotate()
                    continue
                print(f"[warn] LLM 429, venter {retry:.0f}s")
                time.sleep(retry + 1)
        raise QuotaExceeded("alle LLM-modeller har brukt opp dagskvoten")

    def _rotate(self) -> None:
        self._target_index += 1
        self.model, self.api_key = self._targets[self._target_index % len(self._targets)]

    def _throttle(self) -> None:
        remaining = self.min_interval - (time.monotonic() - self._last_call)
        if remaining > 0:
            time.sleep(remaining)
        self._last_call = time.monotonic()

    def _request(self, prompt: str) -> str:
        if self.provider == "ollama":
            return self._ollama(prompt)
        if self.provider == "gemini":
            return self._gemini(prompt)
        return self._openai_compatible(prompt)

    def _openai_compatible(self, prompt: str) -> str:
        response = requests.post(
            f"{self.base_url}/chat/completions",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": self.model,
                "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}],
                "response_format": {"type": "json_object"},
                "temperature": self.temperature,
            },
            timeout=self.timeout,
        )
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"]

    def _gemini(self, prompt: str) -> str:
        response = requests.post(
            f"{self.base_url}/models/{self.model}:generateContent",
            params={"key": self.api_key},
            json={
                "systemInstruction": {"parts": [{"text": SYSTEM}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {
                    "responseMimeType": "application/json",
                    "temperature": self.temperature,
                },
            },
            timeout=self.timeout,
        )
        response.raise_for_status()
        parts = response.json()["candidates"][0]["content"]["parts"]
        texts = [part.get("text", "") for part in parts if part.get("text")]
        return texts[-1] if texts else ""

    def _ollama(self, prompt: str) -> str:
        response = requests.post(
            f"{self.base_url}/api/generate",
            json={
                "model": self.model,
                "prompt": f"{SYSTEM}\n\n{prompt}",
                "format": "json",
                "stream": False,
                "options": {"temperature": self.temperature},
            },
            timeout=self.timeout,
        )
        response.raise_for_status()
        return response.json().get("response", "")


def _retry_after(text: str) -> float | None:
    text = text or ""
    long_match = re.search(r"retry in (\d+)h(\d+)m([\d.]+)s", text, re.I)
    if long_match:
        return int(long_match.group(1)) * 3600 + int(long_match.group(2)) * 60 + float(long_match.group(3))
    match = re.search(r"retry in ([\d.]+)s", text, re.I)
    return float(match.group(1)) if match else None


def _parse_json(text: str) -> dict:
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip())
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("forventet JSON-objekt")
    return data
