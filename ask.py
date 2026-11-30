"""Type what Dropbear should do; get the motion clip that does it.

    python ask.py "wave hello"                    the 5 best clips from Dropbear's motion library
    python ask.py "kick the ball" --fetch         + download the best clip (NPZ) from Hugging Face into clips/
    python ask.py --interactive                   keep asking

Ranking: with `pip install sentence-transformers` the prompt and every clip description are embedded with
all-MiniLM-L6-v2 and compared by cosine similarity (the same retrieval the live session uses). Without it, a plain
word-overlap score is used, so this runs anywhere with the Python standard library.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LIB = json.loads((ROOT / "data/clips.json").read_text(encoding="utf-8"))
STOP = {"a", "an", "the", "and", "with", "of", "to", "in", "on", "person", "does", "do", "some", "while", "at"}


def words(s: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", s.lower()) if w not in STOP]


class Ranker:
    def __init__(self):
        self.desc = [c["description"] + " " + c["clip"].split("_ts")[0].replace("_", " ") for c in LIB["clips"]]
        try:
            from sentence_transformers import SentenceTransformer
            self.model = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2")
            self.emb = self.model.encode(self.desc, normalize_embeddings=True)
            self.how = "MiniLM embeddings"
        except Exception:
            self.model = None
            docs = [set(words(d)) for d in self.desc]
            n = len(docs)
            self.idf = {w: math.log(n / sum(w in d for d in docs)) + 1.0 for d in docs for w in d}
            self.docs = docs
            self.how = "word overlap (install sentence-transformers for semantic ranking)"

    def rank(self, prompt: str, k: int = 5) -> list[tuple[float, dict]]:
        if self.model is not None:
            q = self.model.encode([prompt], normalize_embeddings=True)[0]
            scores = (self.emb @ q).tolist()
        else:
            q = set(words(prompt))
            scores = [sum(self.idf.get(w, 0.0) for w in q & d) / (1.0 + 0.1 * len(d)) for d in self.docs]
        best = sorted(range(len(scores)), key=lambda i: -scores[i])[:k]
        return [(scores[i], LIB["clips"][i]) for i in best]


def fetch(clip: dict) -> Path:
    url = f"https://huggingface.co/datasets/{LIB['hf_repo']}/resolve/main/{clip['hf']}"
    out = ROOT / "clips" / Path(clip["hf"]).name
    out.parent.mkdir(exist_ok=True)
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "dropbear-llm-control"}), timeout=60) as r:
        out.write_bytes(r.read())
    return out


def answer(r: Ranker, prompt: str, get: bool) -> None:
    hits = r.rank(prompt)
    print(f'\n"{prompt}"  ({r.how})')
    for s, c in hits:
        print(f"  {s:6.3f}  {c['clip']:52s} {c['seconds']:5.1f} s  {c['description'][:70]}")
    if get and hits:
        p = fetch(hits[0][1])
        print(f"  -> {p}  (preview it: python <dropbear_motions>/tools/preview.py {p})")


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("prompt", nargs="?")
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--interactive", action="store_true")
    a = ap.parse_args()
    r = Ranker()
    if a.prompt:
        answer(r, a.prompt, a.fetch)
    if a.interactive or not a.prompt:
        while True:
            try:
                p = input("\nwhat should Dropbear do? (empty to quit) > ").strip()
            except EOFError:
                break
            if not p:
                break
            answer(r, p, a.fetch)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
