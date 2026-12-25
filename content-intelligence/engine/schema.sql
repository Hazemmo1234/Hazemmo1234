PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS sources(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, family TEXT NOT NULL, homepage TEXT,
  cost TEXT NOT NULL DEFAULT 'free', needs_key INTEGER NOT NULL DEFAULT 0, note TEXT);
CREATE TABLE IF NOT EXISTS collector_runs(
  id INTEGER PRIMARY KEY, source_id TEXT NOT NULL REFERENCES sources(id),
  started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL DEFAULT 'running',
  units_ok INTEGER DEFAULT 0, units_failed INTEGER DEFAULT 0, units_skipped INTEGER DEFAULT 0,
  records INTEGER DEFAULT 0, new_records INTEGER DEFAULT 0, error TEXT);
-- last success per unit of work: makes collectors resumable
CREATE TABLE IF NOT EXISTS collector_state(
  source_id TEXT NOT NULL REFERENCES sources(id), unit TEXT NOT NULL, last_success TEXT NOT NULL,
  PRIMARY KEY(source_id, unit));

CREATE TABLE IF NOT EXISTS topics(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, name_ar TEXT, category TEXT, fit INTEGER NOT NULL DEFAULT 0,
  science_query TEXT, active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS keywords(
  id INTEGER PRIMARY KEY, text TEXT NOT NULL, norm TEXT NOT NULL, language TEXT NOT NULL,
  topic_id TEXT NOT NULL REFERENCES topics(id), intent TEXT NOT NULL, origin TEXT NOT NULL DEFAULT 'seed',
  parent_id INTEGER REFERENCES keywords(id), tracked INTEGER NOT NULL DEFAULT 0, probe INTEGER NOT NULL DEFAULT 0,
  proxy INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
  UNIQUE(norm, topic_id));

-- one row per Google Trends answer. Values are RELATIVE (0-100 within that answer), never volumes.
CREATE TABLE IF NOT EXISTS search_observations(
  id INTEGER PRIMARY KEY, keyword_id INTEGER NOT NULL REFERENCES keywords(id), source_id TEXT NOT NULL REFERENCES sources(id),
  region TEXT NOT NULL, property TEXT NOT NULL, timeframe TEXT NOT NULL, date_start TEXT, date_end TEXT,
  mean_index REAL, nonzero_share REAL, is_empty INTEGER NOT NULL DEFAULT 0, url TEXT, collected_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS search_points(
  observation_id INTEGER NOT NULL REFERENCES search_observations(id), date TEXT NOT NULL, value INTEGER NOT NULL,
  partial INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(observation_id, date)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS related_queries(
  observation_id INTEGER NOT NULL REFERENCES search_observations(id), kind TEXT NOT NULL, query TEXT NOT NULL,
  value INTEGER, formatted TEXT, PRIMARY KEY(observation_id, kind, query));
-- keyword vs anchor on one shared scale
CREATE TABLE IF NOT EXISTS search_comparisons(
  id INTEGER PRIMARY KEY, keyword_id INTEGER NOT NULL REFERENCES keywords(id), source_id TEXT NOT NULL REFERENCES sources(id),
  anchor TEXT NOT NULL, region TEXT NOT NULL, property TEXT NOT NULL, timeframe TEXT NOT NULL,
  keyword_mean REAL NOT NULL, anchor_mean REAL NOT NULL, ratio REAL, url TEXT, collected_at TEXT NOT NULL);
-- autocomplete: presence only, not measured demand
CREATE TABLE IF NOT EXISTS suggestions(
  id INTEGER PRIMARY KEY, keyword_id INTEGER NOT NULL REFERENCES keywords(id), source_id TEXT NOT NULL REFERENCES sources(id),
  property TEXT NOT NULL, region TEXT NOT NULL, text TEXT NOT NULL, norm TEXT NOT NULL, language TEXT, intent TEXT,
  rank INTEGER, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, times_seen INTEGER NOT NULL DEFAULT 1,
  UNIQUE(keyword_id, property, norm));
CREATE TABLE IF NOT EXISTS trending_now(
  id INTEGER PRIMARY KEY, source_id TEXT NOT NULL REFERENCES sources(id), region TEXT NOT NULL, query TEXT NOT NULL,
  volume_text TEXT, volume_min INTEGER, started_at TEXT, collected_at TEXT NOT NULL, first_seen TEXT NOT NULL,
  news_url TEXT, news_title TEXT, UNIQUE(region, query, started_at));

CREATE TABLE IF NOT EXISTS discussions(
  id INTEGER PRIMARY KEY, source_id TEXT NOT NULL REFERENCES sources(id), platform TEXT NOT NULL, external_id TEXT NOT NULL,
  url TEXT NOT NULL, context_url TEXT, community TEXT, title TEXT, excerpt TEXT, language TEXT, intent TEXT,
  is_question INTEGER NOT NULL DEFAULT 0, egypt_signal INTEGER NOT NULL DEFAULT 0,
  published_at TEXT, published_precision TEXT NOT NULL DEFAULT 'exact', collected_at TEXT NOT NULL, last_seen TEXT NOT NULL, via TEXT,
  UNIQUE(platform, external_id));
CREATE TABLE IF NOT EXISTS discussion_metrics(
  discussion_id INTEGER NOT NULL REFERENCES discussions(id), collected_at TEXT NOT NULL, score INTEGER, replies INTEGER,
  PRIMARY KEY(discussion_id, collected_at));

CREATE TABLE IF NOT EXISTS channels(
  id INTEGER PRIMARY KEY, external_id TEXT NOT NULL UNIQUE, title TEXT, url TEXT NOT NULL, country TEXT, subscribers INTEGER,
  is_competitor INTEGER NOT NULL DEFAULT 0, first_seen TEXT NOT NULL, collected_at TEXT NOT NULL, source_id TEXT);
CREATE TABLE IF NOT EXISTS videos(
  id INTEGER PRIMARY KEY, external_id TEXT NOT NULL UNIQUE, channel_id INTEGER REFERENCES channels(id), source_id TEXT NOT NULL REFERENCES sources(id),
  url TEXT NOT NULL, title TEXT, description TEXT, language TEXT, published_at TEXT, published_precision TEXT NOT NULL DEFAULT 'unknown',
  duration_s INTEGER, first_seen TEXT NOT NULL, collected_at TEXT NOT NULL, last_source_id TEXT, api_checked_at TEXT);
CREATE TABLE IF NOT EXISTS video_metrics(
  video_id INTEGER NOT NULL REFERENCES videos(id), collected_at TEXT NOT NULL, views INTEGER, likes INTEGER, comments INTEGER, source_id TEXT,
  PRIMARY KEY(video_id, collected_at));
CREATE TABLE IF NOT EXISTS transcripts(
  video_id INTEGER PRIMARY KEY REFERENCES videos(id), language TEXT, is_generated INTEGER, text TEXT, collected_at TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS news_articles(
  id INTEGER PRIMARY KEY, source_id TEXT NOT NULL REFERENCES sources(id), url TEXT NOT NULL UNIQUE, title TEXT NOT NULL,
  title_norm TEXT NOT NULL, outlet TEXT, language TEXT, country TEXT, is_injury INTEGER NOT NULL DEFAULT 0,
  published_at TEXT, collected_at TEXT NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS news_dedupe ON news_articles(title_norm, IFNULL(outlet,''));

CREATE TABLE IF NOT EXISTS papers(
  id INTEGER PRIMARY KEY, external_id TEXT NOT NULL UNIQUE, source_id TEXT NOT NULL REFERENCES sources(id), pmid TEXT, doi TEXT,
  url TEXT NOT NULL, title TEXT NOT NULL, journal TEXT, year INTEGER, pub_types TEXT, study_type TEXT, evidence_level TEXT,
  citations INTEGER, abstract TEXT, published_at TEXT, collected_at TEXT NOT NULL);

-- which topics a collected item belongs to
CREATE TABLE IF NOT EXISTS item_topics(
  item_type TEXT NOT NULL, item_id INTEGER NOT NULL, topic_id TEXT NOT NULL REFERENCES topics(id),
  PRIMARY KEY(item_type, item_id, topic_id)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS it_topic ON item_topics(topic_id, item_type);

CREATE TABLE IF NOT EXISTS analysis_runs(id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, window_days INTEGER NOT NULL, note TEXT);
CREATE TABLE IF NOT EXISTS historical_snapshots(
  run_id INTEGER NOT NULL REFERENCES analysis_runs(id), topic_id TEXT NOT NULL REFERENCES topics(id), metric TEXT NOT NULL,
  value REAL, PRIMARY KEY(run_id, topic_id, metric)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS opportunities(
  id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES analysis_runs(id), key TEXT NOT NULL, topic_id TEXT REFERENCES topics(id),
  kind TEXT NOT NULL, title TEXT NOT NULL, trend_class TEXT NOT NULL, total REAL NOT NULL, available_max REAL NOT NULL,
  confidence TEXT NOT NULL, confidence_reason TEXT, flags TEXT, signals_json TEXT NOT NULL, created_at TEXT NOT NULL,
  UNIQUE(run_id, key));
CREATE TABLE IF NOT EXISTS scores(
  opportunity_id INTEGER NOT NULL REFERENCES opportunities(id), component TEXT NOT NULL, points REAL, max_points REAL NOT NULL,
  explanation TEXT NOT NULL, PRIMARY KEY(opportunity_id, component));
CREATE TABLE IF NOT EXISTS evidence_references(
  opportunity_id INTEGER NOT NULL REFERENCES opportunities(id), role TEXT NOT NULL, item_type TEXT NOT NULL, item_id INTEGER,
  url TEXT NOT NULL, label TEXT, detail TEXT, published_at TEXT, collected_at TEXT, PRIMARY KEY(opportunity_id, role, url));
-- editorial layer written by Claude Code from the evidence (angles, hooks, science notes)
CREATE TABLE IF NOT EXISTS annotations(
  id INTEGER PRIMARY KEY, opportunity_key TEXT NOT NULL, opportunity_id INTEGER REFERENCES opportunities(id),
  body_json TEXT NOT NULL, author TEXT NOT NULL, created_at TEXT NOT NULL);

CREATE VIEW IF NOT EXISTS v_video_latest AS
  SELECT v.*, m.views, m.likes, m.comments, m.collected_at AS metrics_at, m.source_id AS metrics_source, c.title AS channel, c.url AS channel_url,
         c.external_id AS channel_ext, c.subscribers, c.is_competitor
  FROM videos v LEFT JOIN channels c ON c.id=v.channel_id
  LEFT JOIN video_metrics m ON m.video_id=v.id AND m.collected_at=(SELECT MAX(collected_at) FROM video_metrics WHERE video_id=v.id);
CREATE VIEW IF NOT EXISTS v_discussion_latest AS
  SELECT d.*, m.score, m.replies FROM discussions d LEFT JOIN discussion_metrics m
    ON m.discussion_id=d.id AND m.collected_at=(SELECT MAX(collected_at) FROM discussion_metrics WHERE discussion_id=d.id);
