\set ON_ERROR_STOP on
\i /schema/init.sql
\i /schema/migrations/02_v2_upgrade.sql
\i /schema/migrations/03_book_import.sql
\i /schema/migrations/04_enterprise_upgrade.sql
\i /schema/migrations/05_schema_slimdown.sql
\i /schema/migrations/06_drop_outbox_aggregate.sql
\i /schema/migrations/07_markdown_only_cleanup.sql
\i /schema/migrations/08_sentence_window_upgrade.sql
\i /schema/migrations/09_auth_password_and_roles.sql
\i /schema/migrations/10_delivery_and_progress.sql
\i /schema/migrations/11_review_hardening.sql
INSERT INTO zhiyuan_schema_history (version, file_name) VALUES
    (1, 'init.sql'),
    (2, '02_v2_upgrade.sql'),
    (3, '03_book_import.sql'),
    (4, '04_enterprise_upgrade.sql'),
    (5, '05_schema_slimdown.sql'),
    (6, '06_drop_outbox_aggregate.sql'),
    (7, '07_markdown_only_cleanup.sql'),
    (8, '08_sentence_window_upgrade.sql'),
    (9, '09_auth_password_and_roles.sql'),
    (10, '10_delivery_and_progress.sql'),
    (11, '11_review_hardening.sql')
ON CONFLICT (version) DO UPDATE SET file_name = EXCLUDED.file_name;
