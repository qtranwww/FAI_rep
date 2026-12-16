CREATE TABLE IF NOT EXISTS snapshot_imports (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    provider VARCHAR(32) NOT NULL,
    institution_id VARCHAR(32) NOT NULL,
    institution_ror VARCHAR(32) NOT NULL,
    institution_name VARCHAR(255) NOT NULL,
    requested_from_year SMALLINT UNSIGNED NOT NULL,
    requested_to_year SMALLINT UNSIGNED NOT NULL,
    source_filter VARCHAR(512) NOT NULL,
    started_at DATETIME(6) NOT NULL,
    completed_at DATETIME(6) NULL,
    reported_work_count INT UNSIGNED NULL,
    imported_work_count INT UNSIGNED NOT NULL DEFAULT 0,
    status ENUM('running', 'completed', 'failed') NOT NULL,
    error_message TEXT NULL,
    PRIMARY KEY (id),
    INDEX idx_snapshot_status_completed (status, completed_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS works (
    openalex_id VARCHAR(32) NOT NULL,
    doi VARCHAR(512) NULL,
    title TEXT NULL,
    publication_year SMALLINT UNSIGNED NOT NULL,
    publication_date DATE NULL,
    work_type VARCHAR(64) NULL,
    cited_by_count INT UNSIGNED NOT NULL DEFAULT 0,
    is_open_access BOOLEAN NULL,
    raw_json JSON NOT NULL,
    snapshot_import_id BIGINT UNSIGNED NOT NULL,
    imported_at DATETIME(6) NOT NULL,
    PRIMARY KEY (openalex_id),
    INDEX idx_works_publication_year (publication_year),
    CONSTRAINT fk_works_snapshot
        FOREIGN KEY (snapshot_import_id) REFERENCES snapshot_imports(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
