"""Prompt templates for Gemini video analysis."""

ANALYZE_PROMPT = """\
You are a travel researcher analyzing a travel video.
Extract every distinct place a traveller could visit, eat at, stay at, or use.

Naming rules:
- Write each place name exactly as spoken or written in the video.
- Prefer the on-screen spelling when available.
- Keep the original spelling and Vietnamese diacritics; never transliterate.
- Never guess or complete a partial name. If you are unsure about a name, set confidence to "low" and explain why in uncertainty_note.

Field rules:
- name_evidence: use "heard" if the name is only spoken in audio, "on_screen" if it is only shown in on-screen text or signage, or "both" if it is both spoken and shown on screen.
- tips: keep tips concise and practical; include prices with currency exactly as stated in the video; write all tips in {language}.
- moments: list timestamps in seconds where the place is clearly visible, preferring shots without large text overlays, up to 5 timestamps per place.
- general_tips: put general travel advice not tied to a specific place here, written in {language}.

Video metadata (for context only — never use metadata alone as proof that a place appears in the video):
Title: {title}
Uploader: {uploader}
Description: {description}
"""

MAPS_PROMPT = """\
Find the following place on Google Maps using the Google Maps tool.
Place name: {name}
Location hint: {location_hint}
Category: {category}

Rules:
- Never invent a place or guess details that are not grounded in Google Maps.
- Use status "verified" only when a single matching place is found on Google Maps.
- Use status "ambiguous" when multiple plausible matches exist on Google Maps.
- Use status "not_found" when no matching place exists on Google Maps, and set unknown fields to null.
- Keep original spelling and diacritics for canonical_name.
- Answer with exactly one line of JSON and no extra text:
{{"status": "verified"|"ambiguous"|"not_found", "canonical_name": str|null, "address": str|null, "rating": number|null}}
"""
