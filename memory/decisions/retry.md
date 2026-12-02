# Retry policy

Retries are capped at **4 attempts** with **exponential backoff**.

Beyond four attempts the upstream queue duplicates work, so the fifth retry is a
bug, not a safety net.
