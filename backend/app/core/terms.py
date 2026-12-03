"""
The version of the Terms of Service and Privacy Policy users must accept.

Change CURRENT_TERMS_VERSION whenever either document changes materially
(docs/legal/TERMS_OF_SERVICE.md, PRIVACY_POLICY.md and their copies in
frontend/src/legal/): everyone is then asked to accept again the next time
they open the app. Keep it equal to the "Version" line at the top of the
terms. Each acceptance is recorded in terms_acceptances.
"""
# 2026-11-30: the Privacy Policy explains Sam (section 4.1); the Terms' text
# is unchanged.
CURRENT_TERMS_VERSION = "2026-11-30"
