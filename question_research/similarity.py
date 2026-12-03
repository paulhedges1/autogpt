"""Estimate how closely a fresh thread resembles the threads AI engines already cite.

This is an estimate, not a measurement: it compares the wording and the question pattern of a candidate with
the titles of threads that DataForSEO recorded as cited by Google AI Overviews. It cannot predict whether an
engine will cite the candidate.
"""
import math
import re
from collections import Counter

STOP = set("""a an the and or of to in on for with is are was were be been it its this that these those i my me we our you your he she they
them his her their at by from as but if so do does did not no can could would should will just about into than then there here what which who
whom how why when where any some more most very also have has had get got am im ive dont cant please help need want like really""".split())

# Question patterns. Each is a name and a regex; the share of cited threads showing a pattern sets its weight.
PATTERNS = {
    "Review request": r"\b(review|rate|roast|feedback|critique|thoughts on|rip apart|brutal\w*|ruthless|wrong with)\b",
    "ATS": r"\b(ats|applicant tracking|keyword)\b",
    "Format or template": r"\b(format|template|layout|font|pages|length|how long|one page|single page)\b",
    "CV vs resume": r"\b(cv vs|resume vs|difference between|cv or resume|resume or cv|do they mean)\b",
    "Hobbies, skills or summary": r"\b(hobbies|interests|skills|summary|personal statement|reference|references)\b",
    "Writing service or builder": r"\b(service|services|writer|writers|builder|scam|worth it|worth|fiverr)\b",
    "No experience or graduate": r"\b(no experience|zero experience|0 experience|graduate|grad|fresher|first cv|first job|student|entry level)\b",
    "Gap or career change": r"\b(gap|career change|career changer|changing careers|switch|pivot|unemployed)\b",
    "Cover letter": r"\b(cover letter|cover letters)\b",
    "Gulf or UK market": r"\b(uk|british|dubai|uae|saudi|ksa|gulf|qatar|abu dhabi|emirates)\b",
}


def tokens(text):
    text = text.lower().replace("résumé", "resume").replace("curriculum vitae", "cv")
    words = re.findall(r"[a-z0-9]+", text)
    out = []
    for w in words:
        if w in STOP or len(w) < 2:
            continue
        if w == "resume" or w == "resumes" or w == "cvs":
            w = "cv" if w == "cvs" else "resume"
        if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.append("cv" if w == "resume" else w)  # CV and resume are interchangeable for this purpose
    return out


def patterns_in(text):
    return [name for name, rx in PATTERNS.items() if re.search(rx, text, re.I)]


class Reference:
    def __init__(self, cited_titles, candidate_titles):
        """cited_titles: list of (title, weight). candidate_titles feed the document frequencies."""
        self.refs = [(Counter(tokens(t)), w, t) for t, w in cited_titles if tokens(t)]
        docs = [set(tokens(t)) for t, _ in cited_titles] + [set(tokens(t)) for t in candidate_titles]
        n = len(docs) or 1
        df = Counter(w for d in docs for w in d)
        self.idf = {w: math.log((n + 1) / (c + 1)) + 1 for w, c in df.items()}
        total_w = sum(w for _, w, _ in self.refs) or 1
        counts = Counter()
        for _, w, t in self.refs:
            for name in patterns_in(t):
                counts[name] += w
        self.share = {name: counts[name] / total_w for name in PATTERNS}

    def vec(self, counter):
        v = {w: c * self.idf.get(w, 1.0) for w, c in counter.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return v, norm

    def score(self, title):
        """Return (0 to 100, matched pattern names, closest cited title)."""
        c = Counter(tokens(title))
        if not c or not self.refs:
            return 0, [], ""
        v, vn = self.vec(c)
        sims = []
        for rc, w, t in self.refs:
            rv, rn = self.vec(rc)
            dot = sum(x * rv.get(k, 0) for k, x in v.items())
            sims.append((dot / (vn * rn), w, t))
        sims.sort(key=lambda s: -s[0])
        top = sims[:5]
        wsum = sum(math.log(1 + w) + 1 for _, w, _ in top)
        cos = sum(s * (math.log(1 + w) + 1) for s, w, _ in top) / wsum
        found = patterns_in(title)
        pat = min(1.0, sum(self.share.get(n, 0) for n in found) / 0.6)
        total = 100 * (0.55 * min(1.0, cos / 0.45) + 0.45 * pat)
        return round(total), found, sims[0][2]
