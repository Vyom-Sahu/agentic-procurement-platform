-- Local demo roles. The passwords match .env.example and are never used outside the compose stack.
CREATE ROLE procurement_admin LOGIN PASSWORD 'procurement-admin-local-pw';
CREATE ROLE app_rw LOGIN PASSWORD 'app-rw-local-pw';
CREATE ROLE erp_readonly LOGIN PASSWORD 'erp-readonly-local-pw';
CREATE ROLE audit_writer LOGIN PASSWORD 'audit-writer-local-pw';
CREATE ROLE docs_writer LOGIN PASSWORD 'docs-writer-local-pw';

ALTER ROLE erp_readonly SET default_transaction_read_only = on;
ALTER ROLE erp_readonly SET statement_timeout = '15s';
