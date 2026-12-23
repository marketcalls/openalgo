-- An agent store as release 2.0.4.4 (tag openalgo-v3-look-broker-keys-security) made it: its
-- init_db, then bots, chats, routines, a check-back and a watch through its own functions.
BEGIN TRANSACTION;
CREATE TABLE ag_audit (
	id INTEGER NOT NULL, 
	ts DATETIME NOT NULL, 
	phase VARCHAR(16) NOT NULL, 
	tool VARCHAR(120) NOT NULL, 
	conversation_id INTEGER, 
	run_id VARCHAR(120), 
	args JSON, 
	risk_verdict VARCHAR(60), 
	ok BOOLEAN, 
	response JSON, 
	order_ids JSON, 
	user_id VARCHAR(80), 
	bot_id INTEGER, 
	paper BOOLEAN, 
	PRIMARY KEY (id)
);
CREATE TABLE ag_bot (
	id INTEGER NOT NULL, 
	user_id VARCHAR(80) NOT NULL, 
	may_trade BOOLEAN NOT NULL, 
	archived BOOLEAN DEFAULT 0 NOT NULL, 
	position INTEGER NOT NULL, 
	name VARCHAR(80) NOT NULL, 
	description VARCHAR(300), 
	instructions TEXT, 
	color VARCHAR(20), 
	face_color VARCHAR(8), 
	shape VARCHAR(16), 
	model_id INTEGER, 
	reasoning_effort VARCHAR(10), 
	toolkits JSON, 
	connectors JSON, 
	skills JSON, 
	paper BOOLEAN NOT NULL, 
	automations_on BOOLEAN DEFAULT 1 NOT NULL, 
	commands_on BOOLEAN DEFAULT 0 NOT NULL, 
	command_level VARCHAR(8) DEFAULT 'ask' NOT NULL, 
	command_folder TEXT, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);
INSERT INTO "ag_bot" VALUES(1,'bots-tests',0,0,0,'Asking desk',NULL,NULL,NULL,NULL,NULL,NULL,NULL,'null','null','[]',0,1,0,'ask',NULL,'2026-12-22 23:16:54.302424','2026-12-22 23:16:54.302429');
INSERT INTO "ag_bot" VALUES(2,'bots-tests',0,0,0,'Full desk',NULL,NULL,NULL,NULL,NULL,NULL,NULL,'null','null','[]',0,1,1,'full',NULL,'2026-12-22 23:16:54.316042','2026-12-22 23:16:54.326697');
INSERT INTO "ag_bot" VALUES(3,'bots-tests',0,0,0,'Auto desk',NULL,NULL,NULL,NULL,NULL,NULL,NULL,'null','null','[]',0,1,1,'auto',NULL,'2026-12-22 23:16:54.337536','2026-12-22 23:16:54.348291');
CREATE TABLE ag_bot_change (
	id INTEGER NOT NULL, 
	user_id VARCHAR(80) NOT NULL, 
	bot_id INTEGER NOT NULL, 
	at DATETIME NOT NULL, 
	actor VARCHAR(10) NOT NULL, 
	field VARCHAR(40) NOT NULL, 
	summary VARCHAR(300) NOT NULL, 
	"before" TEXT NOT NULL, 
	"after" TEXT NOT NULL, 
	restorable BOOLEAN NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE ag_builtin_bot (
	id INTEGER NOT NULL, 
	may_trade BOOLEAN NOT NULL, 
	name VARCHAR(80) NOT NULL, 
	description VARCHAR(300), 
	instructions TEXT, 
	color VARCHAR(20), 
	face_color VARCHAR(8), 
	shape VARCHAR(16), 
	model_id INTEGER, 
	reasoning_effort VARCHAR(10), 
	toolkits JSON, 
	connectors JSON, 
	skills JSON, 
	paper BOOLEAN NOT NULL, 
	automations_on BOOLEAN DEFAULT 1 NOT NULL, 
	commands_on BOOLEAN DEFAULT 0 NOT NULL, 
	command_level VARCHAR(8) DEFAULT 'ask' NOT NULL, 
	command_folder TEXT, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);
INSERT INTO "ag_builtin_bot" VALUES(1,1,'OpenAlgo',NULL,NULL,'green',NULL,'hexagon',NULL,NULL,'null','null','[]',0,1,0,'ask',NULL,'2026-12-22 23:16:54.253236','2026-12-22 23:16:54.253240');
CREATE TABLE ag_channel (
	id INTEGER NOT NULL, 
	user_id VARCHAR(80) NOT NULL, 
	kind VARCHAR(16) NOT NULL, 
	external_id VARCHAR(64) NOT NULL, 
	chat_id VARCHAR(64) NOT NULL, 
	label VARCHAR(120) NOT NULL, 
	bot_id INTEGER, 
	conversation_id INTEGER, 
	trading BOOLEAN NOT NULL, 
	enabled BOOLEAN DEFAULT 1 NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_ag_channel_owner UNIQUE (user_id, kind), 
	CONSTRAINT uq_ag_channel_account UNIQUE (kind, external_id)
);
CREATE TABLE ag_check_back (
	id INTEGER NOT NULL, 
	user_id VARCHAR(80) NOT NULL, 
	bot_id INTEGER, 
	conversation_id INTEGER NOT NULL, 
	note VARCHAR(500) NOT NULL, 
	due_at DATETIME NOT NULL, 
	retry_at DATETIME, 
	status VARCHAR(12) NOT NULL, 
	outcome VARCHAR(300), 
	options JSON, 
	watch_id INTEGER, 
	sent JSON, 
	resumed_at DATETIME, 
	created_at DATETIME NOT NULL, 
	ended_at DATETIME, 
	PRIMARY KEY (id), 
	FOREIGN KEY(conversation_id) REFERENCES ag_conversation (id) ON DELETE CASCADE
);
INSERT INTO "ag_check_back" VALUES(1,'bots-tests',NULL,1,'Look at SBIN again','2026-12-21 04:00:00.000000',NULL,'pending',NULL,'{"trading_enabled": false, "send_to": ["slack"]}',NULL,NULL,NULL,'2026-12-22 23:16:54.490326',NULL);
CREATE TABLE ag_command_rule (
	id INTEGER NOT NULL, 
	user_id VARCHAR(80) NOT NULL, 
	bot_id INTEGER, 
	engine VARCHAR(20) NOT NULL, 
	folder TEXT NOT NULL, 
	command TEXT NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE ag_command_run (
	id INTEGER NOT NULL, 
	user_id VARCHAR(80) NOT NULL, 
	bot_id INTEGER, 
	conversation_id INTEGER, 
	run_id VARCHAR(120), 
	engine VARCHAR(20) NOT NULL, 
	command TEXT NOT NULL, 
	folder TEXT NOT NULL, 
	level VARCHAR(8) NOT NULL, 
	approved_by VARCHAR(10) NOT NULL, 
	outcome VARCHAR(12) NOT NULL, 
	exit_code INTEGER, 
	duration_ms INTEGER, 
	started_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE ag_conversation (
	id INTEGER NOT NULL, 
	user_id VARCHAR(80) NOT NULL, 
	title VARCHAR(300), 
	surface VARCHAR(20) NOT NULL, 
	agno_session_id VARCHAR(120), 
	bot_id INTEGER, 
	model_id INTEGER, 
	command_level VARCHAR(8), 
	noticed_through INTEGER, 
	setting_up BOOLEAN DEFAULT 0 NOT NULL, 
	opened_on VARCHAR(20), 
	kind VARCHAR(10), 
	routine_id INTEGER, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);
INSERT INTO "ag_conversation" VALUES(1,'bots-tests','Built-in chat','chat',NULL,NULL,NULL,NULL,NULL,0,NULL,NULL,NULL,'2026-12-22 23:16:54.360613','2026-12-22 23:16:54.360616');
INSERT INTO "ag_conversation" VALUES(2,'bots-tests','Asking desk chat','chat',NULL,1,NULL,NULL,NULL,0,NULL,NULL,NULL,'2026-12-22 23:16:54.373263','2026-12-22 23:16:54.373266');
INSERT INTO "ag_conversation" VALUES(3,'bots-tests','Full desk chat','chat',NULL,2,NULL,'ask',NULL,0,NULL,NULL,NULL,'2026-12-22 23:16:54.383956','2026-12-22 23:16:54.406845');
INSERT INTO "ag_conversation" VALUES(4,'bots-tests','Auto desk chat','chat',NULL,3,NULL,NULL,NULL,0,NULL,NULL,NULL,'2026-12-22 23:16:54.395300','2026-12-22 23:16:54.395304');
CREATE TABLE ag_conversation_id_floor (
	id INTEGER NOT NULL, 
	highest INTEGER NOT NULL, 
	PRIMARY KEY (id)
);
INSERT INTO "ag_conversation_id_floor" VALUES(1,4);
CREATE TABLE ag_engine (
	kind VARCHAR(32) NOT NULL, 
	enabled BOOLEAN NOT NULL, 
	cli_path TEXT, 
	confinement VARCHAR(20) NOT NULL, 
	confinement_reason TEXT, 
	confined_fingerprint TEXT, 
	confined_at DATETIME, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (kind)
);
CREATE TABLE ag_engine_session (
	id INTEGER NOT NULL, 
	conversation_id INTEGER NOT NULL, 
	engine_kind VARCHAR(32) NOT NULL, 
	engine_session_id VARCHAR(128), 
	generation INTEGER NOT NULL, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(conversation_id) REFERENCES ag_conversation (id) ON DELETE CASCADE
);
CREATE TABLE ag_imported_call (
	id INTEGER NOT NULL, 
	user_id VARCHAR(80) NOT NULL, 
	bot_id INTEGER, 
	at DATETIME NOT NULL, 
	tool VARCHAR(120) NOT NULL, 
	line TEXT NOT NULL, 
	outcome VARCHAR(10) NOT NULL, 
	paper BOOLEAN, 
	order_ids JSON, 
	chat VARCHAR(300), 
	transfer_id INTEGER, 
	PRIMARY KEY (id)
);
CREATE TABLE ag_inbox (
	id INTEGER NOT NULL, 
	user_id VARCHAR(80) NOT NULL, 
	bot_id INTEGER, 
	conversation_id INTEGER, 
	kind VARCHAR(12) NOT NULL, 
	origin VARCHAR(16) NOT NULL, 
	subject VARCHAR(200) NOT NULL, 
	text TEXT NOT NULL, 
	created_at DATETIME NOT NULL, 
	read_at DATETIME, 
	link VARCHAR(200), 
	state VARCHAR(10) DEFAULT 'settled' NOT NULL, 
	card JSON, 
	run_id VARCHAR(64), 
	request_id VARCHAR(64), 
	routine_id INTEGER, 
	expires_at DATETIME, 
	settled_at DATETIME, 
	settled_by VARCHAR(12), 
	outcome VARCHAR(300), 
	PRIMARY KEY (id), 
	FOREIGN KEY(conversation_id) REFERENCES ag_conversation (id) ON DELETE CASCADE
);
CREATE TABLE ag_mcp_server (
	id INTEGER NOT NULL, 
	"key" VARCHAR(32) NOT NULL, 
	source VARCHAR(16) NOT NULL, 
	module_slug VARCHAR(24), 
	title VARCHAR(120), 
	url TEXT, 
	description TEXT, 
	use_for TEXT, 
	enabled BOOLEAN NOT NULL, 
	header_names JSON, 
	trusted_tools JSON, 
	tool_permissions JSON, 
	default_permission VARCHAR(8), 
	server_info JSON, 
	auth_method VARCHAR(8), 
	show_views BOOLEAN, 
	config_rev INTEGER NOT NULL, 
	tested_rev INTEGER, 
	last_test_ok BOOLEAN, 
	last_tested_at DATETIME, 
	last_test_message TEXT, 
	last_test_tools JSON, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);
INSERT INTO "ag_mcp_server" VALUES(1,'nse_bhavcopy','builtin','nse',NULL,NULL,NULL,NULL,1,'[]','[]','{}',NULL,NULL,NULL,NULL,0,NULL,NULL,NULL,NULL,NULL,'2026-12-22 23:16:54.212225','2026-12-22 23:16:54.236155');
INSERT INTO "ag_mcp_server" VALUES(2,'nse_cm_market','builtin','nse',NULL,NULL,NULL,NULL,1,'[]','[]','{}',NULL,NULL,NULL,NULL,0,NULL,NULL,NULL,NULL,NULL,'2026-12-22 23:16:54.222167','2026-12-22 23:16:54.236387');
CREATE TABLE ag_memory (
	id INTEGER NOT NULL, 
	user_id VARCHAR(80) NOT NULL, 
	bot_id INTEGER NOT NULL, 
	notes TEXT NOT NULL, 
	archive TEXT NOT NULL, 
	forgotten TEXT DEFAULT '' NOT NULL, 
	revision INTEGER NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_ag_memory_owner UNIQUE (user_id, bot_id)
);
CREATE TABLE ag_memory_change (
	id INTEGER NOT NULL, 
	user_id VARCHAR(80) NOT NULL, 
	bot_id INTEGER NOT NULL, 
	at DATETIME NOT NULL, 
	actor VARCHAR(10) NOT NULL, 
	conversation_id INTEGER, 
	summary VARCHAR(300) NOT NULL, 
	revision INTEGER NOT NULL, 
	notes_before TEXT NOT NULL, 
	notes_after TEXT NOT NULL, 
	archive_before TEXT, 
	archive_after TEXT, 
	forgotten_before TEXT, 
	forgotten_after TEXT, 
	PRIMARY KEY (id)
);
CREATE TABLE ag_message (
	id INTEGER NOT NULL, 
	conversation_id INTEGER NOT NULL, 
	role VARCHAR(20) NOT NULL, 
	content TEXT NOT NULL, 
	tools JSON, 
	notices JSON, 
	origin VARCHAR(20), 
	sent_mid_turn BOOLEAN NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(conversation_id) REFERENCES ag_conversation (id) ON DELETE CASCADE
);
CREATE TABLE ag_provider_model (
	id INTEGER NOT NULL, 
	provider_kind VARCHAR(32) NOT NULL, 
	model_name VARCHAR(200) NOT NULL, 
	display_name VARCHAR(200) NOT NULL, 
	base_url VARCHAR(500), 
	enabled BOOLEAN NOT NULL, 
	is_default BOOLEAN NOT NULL, 
	supports_reasoning BOOLEAN NOT NULL, 
	default_reasoning_effort VARCHAR(16) NOT NULL, 
	supports_vision BOOLEAN NOT NULL, 
	tools_unreliable BOOLEAN NOT NULL, 
	last_tested_at DATETIME, 
	last_test_ok BOOLEAN, 
	last_test_error TEXT, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_ag_provider_model_identity UNIQUE (provider_kind, model_name, base_url)
);
CREATE TABLE ag_queued_message (
	id INTEGER NOT NULL, 
	conversation_id INTEGER NOT NULL, 
	user_id VARCHAR(80) NOT NULL, 
	content TEXT NOT NULL, 
	options JSON, 
	steer_group VARCHAR(40), 
	held VARCHAR(16), 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(conversation_id) REFERENCES ag_conversation (id) ON DELETE CASCADE
);
CREATE TABLE ag_routine (
	id INTEGER NOT NULL, 
	user_id VARCHAR(80) NOT NULL, 
	bot_id INTEGER, 
	name VARCHAR(80) NOT NULL, 
	task TEXT NOT NULL, 
	search_words TEXT, 
	schedule JSON NOT NULL, 
	"trigger" VARCHAR(10) DEFAULT 'schedule' NOT NULL, 
	event JSON, 
	webhook_hash VARCHAR(64), 
	enabled BOOLEAN DEFAULT 1 NOT NULL, 
	options JSON, 
	kind VARCHAR(10) DEFAULT 'ai' NOT NULL, 
	code TEXT, 
	check_spec JSON, 
	check_state JSON, 
	time_limit INTEGER, 
	approved_code VARCHAR(64), 
	ai_runs_per_day INTEGER DEFAULT '24' NOT NULL, 
	capped_on VARCHAR(10), 
	runs_left INTEGER, 
	failures INTEGER DEFAULT '0' NOT NULL, 
	failed_at DATETIME, 
	undo JSON, 
	due_from DATETIME, 
	delivery_error VARCHAR(300), 
	delivery_failed_at DATETIME, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);
INSERT INTO "ag_routine" VALUES(1,'bots-tests',NULL,'Slack team report','Check my positions',NULL,'{"kind": "daily", "at": "09:20", "days": "12345", "every_minutes": 0, "until": "", "trading_days": false, "cron": "", "repeat": 0}','schedule','null',NULL,1,'{"web_search": true, "trading_enabled": false, "send_to": ["slack"], "report_to": "main"}','ai',NULL,'null',NULL,NULL,NULL,24,NULL,NULL,0,NULL,NULL,NULL,NULL,NULL,'2026-12-22 23:16:54.422688','2026-12-22 23:16:54.422694');
INSERT INTO "ag_routine" VALUES(2,'bots-tests',2,'Discord team report','Check my positions',NULL,'{"kind": "daily", "at": "09:20", "days": "12345", "every_minutes": 0, "until": "", "trading_days": false, "cron": "", "repeat": 0}','schedule','null',NULL,1,'{"web_search": true, "trading_enabled": false, "send_to": ["discord"], "report_to": "main"}','ai',NULL,'null',NULL,NULL,NULL,24,NULL,NULL,0,NULL,NULL,NULL,NULL,NULL,'2026-12-22 23:16:54.438357','2026-12-22 23:16:54.438362');
INSERT INTO "ag_routine" VALUES(3,'bots-tests',NULL,'Everywhere','Check my positions',NULL,'{"kind": "daily", "at": "09:20", "days": "12345", "every_minutes": 0, "until": "", "trading_days": false, "cron": "", "repeat": 0}','schedule','null',NULL,1,'{"web_search": true, "trading_enabled": false, "send_to": ["telegram"], "report_to": "main"}','ai',NULL,'null',NULL,NULL,NULL,24,NULL,NULL,0,NULL,'{"before": {"options": {"web_search": true, "trading_enabled": false, "send_to": ["telegram", "slack", "discord"], "report_to": "main"}}, "at": "2026-12-22T23:16:54.474365+00:00", "on": true, "left": null}',NULL,NULL,NULL,'2026-12-22 23:16:54.450313','2026-12-22 23:16:54.474365');
INSERT INTO "ag_routine" VALUES(4,'bots-tests',NULL,'Telegram only','Check my positions',NULL,'{"kind": "daily", "at": "09:20", "days": "12345", "every_minutes": 0, "until": "", "trading_days": false, "cron": "", "repeat": 0}','schedule','null',NULL,1,'{"web_search": true, "trading_enabled": false, "send_to": ["telegram"], "report_to": "main"}','ai',NULL,'null',NULL,NULL,NULL,24,NULL,NULL,0,NULL,NULL,NULL,NULL,NULL,'2026-12-22 23:16:54.462148','2026-12-22 23:16:54.462151');
CREATE TABLE ag_routine_run (
	id INTEGER NOT NULL, 
	routine_id INTEGER NOT NULL, 
	user_id VARCHAR(80) NOT NULL, 
	scheduled_for DATETIME NOT NULL, 
	status VARCHAR(12) NOT NULL, 
	manual BOOLEAN DEFAULT 0 NOT NULL, 
	source VARCHAR(10) DEFAULT 'schedule' NOT NULL, 
	delivery VARCHAR(80), 
	opening TEXT, 
	conversation_id INTEGER, 
	outcome VARCHAR(300), 
	times INTEGER DEFAULT '1' NOT NULL, 
	first_for DATETIME, 
	started_at DATETIME, 
	ai BOOLEAN DEFAULT 1 NOT NULL, 
	output TEXT, 
	errors TEXT, 
	duration_ms INTEGER, 
	orders JSON, 
	report VARCHAR(8), 
	report_text TEXT, 
	report_question TEXT, 
	report_to INTEGER, 
	report_message INTEGER, 
	finished_at DATETIME, 
	sent JSON, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_ag_routine_run_time UNIQUE (routine_id, scheduled_for), 
	FOREIGN KEY(routine_id) REFERENCES ag_routine (id) ON DELETE CASCADE
);
CREATE TABLE ag_secret (
	id INTEGER NOT NULL, 
	name VARCHAR(200) NOT NULL, 
	ciphertext TEXT NOT NULL, 
	fingerprint VARCHAR(80) NOT NULL, 
	last_used_at DATETIME, 
	PRIMARY KEY (id)
);
CREATE TABLE ag_setting (
	"key" VARCHAR(120) NOT NULL, 
	value TEXT, 
	PRIMARY KEY ("key")
);
INSERT INTO "ag_setting" VALUES('skills_offer','fresh');
CREATE TABLE ag_skill (
	id INTEGER NOT NULL, 
	user_id VARCHAR(80) NOT NULL, 
	bot_id INTEGER NOT NULL, 
	name VARCHAR(64) NOT NULL, 
	description VARCHAR(300) NOT NULL, 
	body TEXT NOT NULL, 
	revision INTEGER NOT NULL, 
	enabled BOOLEAN DEFAULT 1 NOT NULL, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_ag_skill_owner_name UNIQUE (user_id, bot_id, name)
);
CREATE TABLE ag_skill_change (
	id INTEGER NOT NULL, 
	user_id VARCHAR(80) NOT NULL, 
	bot_id INTEGER NOT NULL, 
	at DATETIME NOT NULL, 
	actor VARCHAR(10) NOT NULL, 
	conversation_id INTEGER, 
	name VARCHAR(64) NOT NULL, 
	summary VARCHAR(300) NOT NULL, 
	"before" TEXT, 
	"after" TEXT, 
	PRIMARY KEY (id)
);
CREATE TABLE ag_transfer (
	id INTEGER NOT NULL, 
	user_id VARCHAR(80) NOT NULL, 
	sha256 VARCHAR(64) NOT NULL, 
	kind VARCHAR(16) NOT NULL, 
	label VARCHAR(120) NOT NULL, 
	bots JSON, 
	counts JSON, 
	imported_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_ag_transfer_file UNIQUE (user_id, sha256)
);
CREATE TABLE ag_uploaded_skill (
	id INTEGER NOT NULL, 
	name VARCHAR(64) NOT NULL, 
	description VARCHAR(1024) NOT NULL, 
	files JSON NOT NULL, 
	sha256 VARCHAR(64) NOT NULL, 
	size INTEGER NOT NULL, 
	source VARCHAR(16) DEFAULT 'uploaded' NOT NULL, 
	revision INTEGER DEFAULT '1' NOT NULL, 
	uploaded_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (name)
);
CREATE TABLE ag_usage (
	id INTEGER NOT NULL, 
	ts DATETIME NOT NULL, 
	kind VARCHAR(16) NOT NULL, 
	billing VARCHAR(16) NOT NULL, 
	model VARCHAR(200), 
	conversation_id INTEGER, 
	run_id VARCHAR(120), 
	input_tokens INTEGER NOT NULL, 
	output_tokens INTEGER NOT NULL, 
	cached_tokens INTEGER NOT NULL, 
	reasoning_tokens INTEGER NOT NULL, 
	cost_usd FLOAT, 
	user_id VARCHAR(80), 
	bot_id INTEGER, 
	PRIMARY KEY (id)
);
CREATE TABLE ag_watch (
	id INTEGER NOT NULL, 
	user_id VARCHAR(80) NOT NULL, 
	bot_id INTEGER, 
	conversation_id INTEGER NOT NULL, 
	symbol VARCHAR(60) NOT NULL, 
	exchange VARCHAR(20) NOT NULL, 
	orderid VARCHAR(60), 
	paper BOOLEAN, 
	condition VARCHAR(8) NOT NULL, 
	level FLOAT NOT NULL, 
	note VARCHAR(500) NOT NULL, 
	status VARCHAR(12) NOT NULL, 
	set_price FLOAT, 
	last_price FLOAT, 
	checked_at DATETIME, 
	fired_price FLOAT, 
	fired_words VARCHAR(300), 
	expires_at DATETIME NOT NULL, 
	options JSON, 
	created_at DATETIME NOT NULL, 
	ended_at DATETIME, 
	PRIMARY KEY (id), 
	FOREIGN KEY(conversation_id) REFERENCES ag_conversation (id) ON DELETE CASCADE
);
INSERT INTO "ag_watch" VALUES(1,'bots-tests',NULL,1,'SBIN','NSE',NULL,0,'above',900.0,'SBIN over 900','watching',880.0,880.0,NULL,NULL,NULL,'2027-01-20 04:00:00.000000','{"trading_enabled": false, "send_to": ["discord", "telegram"]}','2026-12-22 23:16:54.509066',NULL);
CREATE INDEX ix_ag_provider_model_enabled ON ag_provider_model (enabled);
CREATE UNIQUE INDEX ix_ag_secret_name ON ag_secret (name);
CREATE INDEX ix_ag_bot_user_id ON ag_bot (user_id);
CREATE INDEX ix_ag_bot_change_owner ON ag_bot_change (user_id, bot_id, id);
CREATE INDEX ix_ag_command_rule_owner ON ag_command_rule (user_id, bot_id);
CREATE INDEX ix_ag_command_run_owner ON ag_command_run (user_id, bot_id, id);
CREATE INDEX ix_ag_skill_change_owner ON ag_skill_change (user_id, bot_id, id);
CREATE INDEX ix_ag_memory_change_owner ON ag_memory_change (user_id, bot_id, id);
CREATE INDEX ix_ag_conversation_agno_session_id ON ag_conversation (agno_session_id);
CREATE INDEX ix_ag_conversation_bot_id ON ag_conversation (bot_id);
CREATE INDEX ix_ag_conversation_user_updated ON ag_conversation (user_id, updated_at);
CREATE INDEX ix_ag_conversation_user_id ON ag_conversation (user_id);
CREATE UNIQUE INDEX ix_ag_routine_webhook_hash ON ag_routine (webhook_hash);
CREATE INDEX ix_ag_routine_user_id ON ag_routine (user_id);
CREATE INDEX ix_ag_audit_conversation_id ON ag_audit (conversation_id);
CREATE INDEX ix_ag_audit_run_id ON ag_audit (run_id);
CREATE INDEX ix_ag_audit_run_ts ON ag_audit (run_id, ts);
CREATE INDEX ix_ag_audit_owner_ts ON ag_audit (user_id, ts);
CREATE INDEX ix_ag_audit_conversation_ts ON ag_audit (conversation_id, ts);
CREATE INDEX ix_ag_usage_owner_ts ON ag_usage (user_id, ts);
CREATE INDEX ix_ag_usage_ts ON ag_usage (ts);
CREATE UNIQUE INDEX ix_ag_mcp_server_key ON ag_mcp_server ("key");
CREATE INDEX ix_ag_imported_call_owner_at ON ag_imported_call (user_id, bot_id, at);
CREATE INDEX ix_ag_message_conversation_created ON ag_message (conversation_id, created_at);
CREATE INDEX ix_ag_message_conversation_id ON ag_message (conversation_id);
CREATE INDEX ix_ag_queued_message_conversation_id ON ag_queued_message (conversation_id);
CREATE INDEX ix_ag_check_back_status_due ON ag_check_back (status, due_at);
CREATE INDEX ix_ag_check_back_conversation_id ON ag_check_back (conversation_id);
CREATE INDEX ix_ag_watch_conversation_id ON ag_watch (conversation_id);
CREATE INDEX ix_ag_watch_orderid ON ag_watch (orderid);
CREATE INDEX ix_ag_watch_status ON ag_watch (status);
CREATE INDEX ix_ag_inbox_run ON ag_inbox (run_id);
CREATE INDEX ix_ag_inbox_open ON ag_inbox (user_id, state, id);
CREATE INDEX ix_ag_inbox_routine ON ag_inbox (routine_id);
CREATE INDEX ix_ag_inbox_conversation_id ON ag_inbox (conversation_id);
CREATE INDEX ix_ag_inbox_user_id ON ag_inbox (user_id);
CREATE INDEX ix_ag_routine_run_report ON ag_routine_run (report, finished_at);
CREATE INDEX ix_ag_routine_run_routine_id ON ag_routine_run (routine_id);
CREATE INDEX ix_ag_routine_run_report_to ON ag_routine_run (report_to);
CREATE UNIQUE INDEX ix_ag_routine_run_delivery ON ag_routine_run (routine_id, delivery);
CREATE INDEX ix_ag_routine_run_chat ON ag_routine_run (conversation_id);
CREATE UNIQUE INDEX uq_ag_engine_session_conversation ON ag_engine_session (conversation_id);
COMMIT;
