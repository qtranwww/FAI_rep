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

CREATE TABLE IF NOT EXISTS authors (
    openalex_id VARCHAR(32) NOT NULL,
    display_name VARCHAR(512) NOT NULL,
    PRIMARY KEY (openalex_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS research_fields (
    openalex_id VARCHAR(32) NOT NULL,
    display_name VARCHAR(512) NOT NULL,
    PRIMARY KEY (openalex_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS work_authors (
    work_id VARCHAR(32) NOT NULL,
    author_id VARCHAR(32) NOT NULL,
    author_position VARCHAR(16) NULL,
    is_corresponding BOOLEAN NOT NULL DEFAULT FALSE,
    is_fsu_affiliated BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY (work_id, author_id),
    INDEX idx_work_authors_author (author_id),
    CONSTRAINT fk_work_authors_work
        FOREIGN KEY (work_id) REFERENCES works(openalex_id) ON DELETE CASCADE,
    CONSTRAINT fk_work_authors_author
        FOREIGN KEY (author_id) REFERENCES authors(openalex_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS work_primary_fields (
    work_id VARCHAR(32) NOT NULL,
    field_id VARCHAR(32) NOT NULL,
    PRIMARY KEY (work_id),
    INDEX idx_work_primary_fields_field (field_id),
    CONSTRAINT fk_work_primary_fields_work
        FOREIGN KEY (work_id) REFERENCES works(openalex_id) ON DELETE CASCADE,
    CONSTRAINT fk_work_primary_fields_field
        FOREIGN KEY (field_id) REFERENCES research_fields(openalex_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS analysis_artifacts (
    id CHAR(36) NOT NULL,
    node_id VARCHAR(16) NOT NULL,
    kind ENUM('root', 'child') NOT NULL,
    parent_id CHAR(36) NULL,
    tool_id VARCHAR(64) NULL,
    plan_json JSON NOT NULL,
    created_at DATETIME(6) NOT NULL,
    PRIMARY KEY (id),
    INDEX idx_analysis_artifacts_parent (parent_id),
    CONSTRAINT fk_analysis_artifacts_parent
        FOREIGN KEY (parent_id) REFERENCES analysis_artifacts(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS artifact_mark_membership (
    artifact_id CHAR(36) NOT NULL,
    mark_key VARCHAR(64) NOT NULL,
    work_id VARCHAR(32) NOT NULL,
    PRIMARY KEY (artifact_id, mark_key, work_id),
    INDEX idx_artifact_membership_work (work_id),
    CONSTRAINT fk_artifact_membership_artifact
        FOREIGN KEY (artifact_id) REFERENCES analysis_artifacts(id) ON DELETE CASCADE,
    CONSTRAINT fk_artifact_membership_work
        FOREIGN KEY (work_id) REFERENCES works(openalex_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
