-- End-to-end test (2 Dec): the company's channel accounts and message templates on the fresh database.
-- A fresh install has none, and the platform has no API, CLI command or migration that creates a WhatsApp or e-mail
-- channel account (only Telegram's is made on first use): without these rows every inbound WhatsApp message is
-- dropped (whatsapp.unknown_phone_number_id). Same rows as live-test/scripts/seed_live.py (the earlier harness),
-- without its demo price list, so the test stays on Arifa's real catalogue. Test data, not a product change.
--   docker exec -i kxlive-postgres-1 psql -U postgres -d pack_automation < live-test/scripts/e2e_seed_channels.sql
SET search_path = automation;
INSERT INTO channel_accounts (channel, provider, external_account_id, display_name, address, purpose,
                              secret_ref, status, region, countries, is_default)
VALUES ('whatsapp','meta_cloud','100000000000001','Arifa Pack (e2e)','+971400000001','customer',
        'e2e','active','gcc',ARRAY['AE','SA','OM','QA','KW','BH'],true),
       ('whatsapp','meta_cloud','100000000000002','Arifa alerts (e2e)','+971400000002',
        'internal_alerts','e2e','active','gcc',ARRAY[]::text[],true),
       ('email','ses','Hamthan@kairoxaitech.com','Arifa Pack sales (e2e)','Hamthan@kairoxaitech.com','customer',
        'e2e','active',null,ARRAY[]::text[],true)
ON CONFLICT (provider, external_account_id) DO NOTHING;

INSERT INTO message_templates (channel, name, language, category, provider_status, subject, body, variables)
SELECT c.channel, t.name, 'en', 'utility', 'approved',
       CASE WHEN c.channel = 'email' THEN 'Arifa Pack' END,
       'Hello {{1}}, this is a live-test template ' || t.name || '.', ARRAY['1']
FROM unnest(ARRAY['approval_request','approval_reminder','change_request','approval_escalation','negotiation_paused',
                  'staff_notice','final_quote_alert','thank_you','order_update','requirement_summary','followup_1',
                  'followup_2','followup_3','reorder_reminder','quote_ready','reopen_24h']) AS t(name)
CROSS JOIN (VALUES ('whatsapp'), ('email')) AS c(channel)
WHERE NOT EXISTS (SELECT 1 FROM message_templates m
                  WHERE m.channel = c.channel AND m.name = t.name AND m.language = 'en');

SELECT channel, purpose, display_name FROM channel_accounts ORDER BY channel, purpose;
SELECT count(*) AS templates FROM message_templates;
