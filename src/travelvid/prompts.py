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
