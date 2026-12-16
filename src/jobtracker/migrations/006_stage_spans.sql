-- 006_stage_spans: how long each application spent in each stage, one row per visit to a stage.
-- Handy in psql too:  SELECT stage, percentile_cont(0.5) WITHIN GROUP (ORDER BY days) FROM application_stage_spans
--                     WHERE NOT is_current GROUP BY stage;

CREATE VIEW application_stage_spans AS
WITH steps AS (
    SELECT application_id, stage, occurred_on,
           lead(occurred_on) OVER w AS next_on,
           lead(stage)       OVER w AS next_stage
    FROM application_events
    WHERE kind = 'stage'
    WINDOW w AS (PARTITION BY application_id ORDER BY occurred_on, position, id)
)
SELECT application_id,
       stage,
       occurred_on                                      AS entered_on,
       next_on                                          AS left_on,       -- NULL while the application is still there
       next_stage,
       COALESCE(next_on, CURRENT_DATE) - occurred_on    AS days,
       next_on IS NULL                                  AS is_current
FROM steps;
