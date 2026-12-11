-- 0005: the 'ask' key scope (M6 RAG). Asking spends LLM compute and reveals text read from the
-- caller's images, which search results never do, so it is granted separately from 'search'.

ALTER TABLE api_keys DROP CONSTRAINT api_keys_scopes_check;
ALTER TABLE api_keys ADD CONSTRAINT api_keys_scopes_check
    CHECK (scopes <@ ARRAY['transform', 'assets:read', 'assets:write', 'search', 'ask']);
