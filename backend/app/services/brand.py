"""
The Rivelle Timetables logo for documents Rivelle makes - timetable PDFs and
invoices. A PNG of the full lockup ("rivelle | [calendar mark] timetables"),
black on transparent, rendered from brand/rivelle-logo-black.svg.
"""
import os

LOGO_PATH = os.path.join(os.path.dirname(__file__), "..", "assets", "rivelle-logo-black.png")
# Width over height of the lockup (956 x 104 in the SVG).
LOGO_RATIO = 956 / 104


def logo_available() -> bool:
    return os.path.exists(LOGO_PATH)
