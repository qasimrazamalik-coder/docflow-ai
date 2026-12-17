-- DocFlow AI schema for Supabase Postgres. Applied once before the first deploy.
-- RLS is on with no policies and API roles are revoked, so Supabase's auto-generated REST API cannot read
-- these tables. The app connects as the table owner and is not affected.
CREATE TABLE IF NOT EXISTS app_settings (
	key VARCHAR(60) NOT NULL, 
	value JSON NOT NULL, 
	updated_by VARCHAR(255), 
	updated_at TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (key)
);
ALTER TABLE app_settings ENABLE ROW LEVEL SECURITY;
CREATE TABLE IF NOT EXISTS documents (
	id VARCHAR(36) NOT NULL, 
	owner VARCHAR(255) NOT NULL, 
	filename VARCHAR(255) NOT NULL, 
	file_type VARCHAR(10) NOT NULL, 
	size_bytes INTEGER NOT NULL, 
	sha256 VARCHAR(64) NOT NULL, 
	char_count INTEGER, 
	page_count INTEGER, 
	status VARCHAR(20), 
	created_at TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (id)
);
CREATE INDEX IF NOT EXISTS ix_documents_sha256 ON documents (sha256);
CREATE INDEX IF NOT EXISTS ix_documents_owner ON documents (owner);
ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
CREATE TABLE IF NOT EXISTS qa_history (
	id VARCHAR(36) NOT NULL, 
	owner VARCHAR(255) NOT NULL, 
	question TEXT NOT NULL, 
	answer TEXT NOT NULL, 
	sources JSON, 
	document_ids JSON, 
	created_at TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (id)
);
CREATE INDEX IF NOT EXISTS ix_qa_history_owner ON qa_history (owner);
ALTER TABLE qa_history ENABLE ROW LEVEL SECURITY;
CREATE TABLE IF NOT EXISTS usage_events (
	id SERIAL NOT NULL, 
	owner VARCHAR(255) NOT NULL, 
	job_id VARCHAR(36), 
	operation VARCHAR(40) NOT NULL, 
	tier VARCHAR(10) NOT NULL, 
	model VARCHAR(120) NOT NULL, 
	prompt_tokens INTEGER, 
	completion_tokens INTEGER, 
	cost_usd FLOAT, 
	cached BOOLEAN, 
	created_at TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (id)
);
CREATE INDEX IF NOT EXISTS ix_usage_events_owner ON usage_events (owner);
ALTER TABLE usage_events ENABLE ROW LEVEL SECURITY;
CREATE TABLE IF NOT EXISTS chunks (
	id VARCHAR(80) NOT NULL, 
	document_id VARCHAR(36), 
	owner VARCHAR(255) NOT NULL, 
	idx INTEGER NOT NULL, 
	page INTEGER, 
	text TEXT NOT NULL, 
	embedding JSON NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(document_id) REFERENCES documents (id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_chunks_document_id ON chunks (document_id);
CREATE INDEX IF NOT EXISTS ix_chunks_owner ON chunks (owner);
ALTER TABLE chunks ENABLE ROW LEVEL SECURITY;
CREATE TABLE IF NOT EXISTS document_files (
	document_id VARCHAR(36) NOT NULL, 
	owner VARCHAR(255) NOT NULL, 
	content BYTEA NOT NULL, 
	PRIMARY KEY (document_id), 
	FOREIGN KEY(document_id) REFERENCES documents (id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_document_files_owner ON document_files (owner);
ALTER TABLE document_files ENABLE ROW LEVEL SECURITY;
CREATE TABLE IF NOT EXISTS jobs (
	id VARCHAR(36) NOT NULL, 
	document_id VARCHAR(36), 
	owner VARCHAR(255) NOT NULL, 
	status VARCHAR(20), 
	steps JSON, 
	error TEXT, 
	created_at TIMESTAMP WITH TIME ZONE, 
	finished_at TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (id), 
	FOREIGN KEY(document_id) REFERENCES documents (id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_jobs_owner ON jobs (owner);
CREATE INDEX IF NOT EXISTS ix_jobs_document_id ON jobs (document_id);
ALTER TABLE jobs ENABLE ROW LEVEL SECURITY;
CREATE TABLE IF NOT EXISTS reports (
	id VARCHAR(36) NOT NULL, 
	job_id VARCHAR(36), 
	document_id VARCHAR(36), 
	owner VARCHAR(255) NOT NULL, 
	document_type VARCHAR(60), 
	summary TEXT, 
	structured JSON, 
	markdown TEXT, 
	created_at TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (id), 
	FOREIGN KEY(job_id) REFERENCES jobs (id) ON DELETE CASCADE, 
	FOREIGN KEY(document_id) REFERENCES documents (id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_reports_owner ON reports (owner);
CREATE INDEX IF NOT EXISTS ix_reports_job_id ON reports (job_id);
CREATE INDEX IF NOT EXISTS ix_reports_document_id ON reports (document_id);
ALTER TABLE reports ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM anon, authenticated;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM anon, authenticated;
