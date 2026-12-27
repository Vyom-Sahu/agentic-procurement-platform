CREATE SCHEMA app AUTHORIZATION procurement_admin;
CREATE SCHEMA erp AUTHORIZATION procurement_admin;
CREATE SCHEMA rag AUTHORIZATION procurement_admin;
CREATE SCHEMA langgraph AUTHORIZATION procurement_admin;

-- USAGE on public stays, so every role resolves the vector type and operators; it holds no tables.
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON SCHEMA app, rag, langgraph FROM erp_readonly;

GRANT USAGE ON SCHEMA app, rag, langgraph, erp TO app_rw;
GRANT USAGE ON SCHEMA erp TO erp_readonly, docs_writer;
GRANT USAGE ON SCHEMA app TO audit_writer, docs_writer;

-- Default privileges must exist before any table does. Single-table grants are issued at the tail
-- of the DDL that creates each table, because default privileges cannot express them.
ALTER DEFAULT PRIVILEGES FOR ROLE procurement_admin IN SCHEMA app, rag, langgraph
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO app_rw;
ALTER DEFAULT PRIVILEGES FOR ROLE procurement_admin IN SCHEMA app, rag, langgraph
    GRANT USAGE, SELECT ON SEQUENCES TO app_rw;
ALTER DEFAULT PRIVILEGES FOR ROLE procurement_admin IN SCHEMA erp
    GRANT SELECT ON TABLES TO erp_readonly, app_rw, docs_writer;
ALTER DEFAULT PRIVILEGES FOR ROLE procurement_admin IN SCHEMA app
    GRANT USAGE, SELECT ON SEQUENCES TO audit_writer;
