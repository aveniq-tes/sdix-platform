-- Run once per SDIX database as the database administrator.
-- Set role passwords separately through the managed secret system; never put
-- credentials in this file. Application tables should be owned by sdix_migrator.

CREATE ROLE sdix_runtime
    LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
CREATE ROLE sdix_migrator
    LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;

GRANT CONNECT ON DATABASE sdix TO sdix_runtime;
GRANT CONNECT ON DATABASE sdix TO sdix_migrator;
GRANT USAGE ON SCHEMA public TO sdix_runtime;
GRANT USAGE, CREATE ON SCHEMA public TO sdix_migrator;

GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO sdix_runtime;
GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO sdix_runtime;

ALTER DEFAULT PRIVILEGES FOR ROLE sdix_migrator IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO sdix_runtime;
ALTER DEFAULT PRIVILEGES FOR ROLE sdix_migrator IN SCHEMA public
    GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO sdix_runtime;

REVOKE UPDATE, DELETE, TRUNCATE ON TABLE
    audit_auditevent,
    mini_admin_miniauditlog,
    policy_accessgrant,
    policy_grantevent,
    policy_policydecision,
    policy_policychangesimulation,
    transformations_transformationapproval
FROM sdix_runtime;

-- Verify object ownership and privileges before using these roles. The runtime
-- account must not own tables, be a member of sdix_migrator, or have BYPASSRLS.