-- Migration 0010: where an AI draft came from (3.7).
-- Draft with AI saves a draft waiting for approval, either copied from one of the approved templates
-- (3.2, mode 'template') or written by the AI itself (3.7, mode 'write'). The review page shows which,
-- with the goal the operator typed and the model that drafted it, so the reviewer knows what they're
-- approving. A scenario a person wrote has none of these.
--   ai_draft_mode    'template' or 'write'; NULL for a scenario a person wrote
--   ai_goal          the goal as typed, up to 1,000 characters (the drafts endpoint's own limit)
--   ai_model         the Ollama model that drafted it
--   ai_template_id   the template it was copied from, for a 'template' draft only
-- 0001's generated_by_ai was never set. It now follows ai_draft_mode, as human_approved follows
-- approval_status (0005), so the two can't disagree.

ALTER TABLE ocmer.test_plans
    ADD COLUMN ai_draft_mode varchar(10),
    ADD COLUMN ai_goal text,
    ADD COLUMN ai_model varchar(100),
    ADD COLUMN ai_template_id varchar(100),
    ADD CONSTRAINT test_plans_ai_draft_mode_valid
        CHECK (ai_draft_mode IS NULL OR ai_draft_mode IN ('template', 'write')),
    -- A draft has its goal and model; a scenario a person wrote has neither. Only a template draft
    -- names a template.
    ADD CONSTRAINT test_plans_ai_draft_origin_consistent CHECK (
        (ai_draft_mode IS NULL) = (ai_goal IS NULL)
        AND (ai_draft_mode IS NULL) = (ai_model IS NULL)
        AND (ai_template_id IS NULL OR ai_draft_mode = 'template')
    ),
    ADD CONSTRAINT test_plans_ai_goal_length
        CHECK (ai_goal IS NULL OR (btrim(ai_goal) <> '' AND char_length(ai_goal) <= 1000)),
    ADD CONSTRAINT test_plans_ai_model_nonempty
        CHECK (ai_model IS NULL OR btrim(ai_model) <> '');

ALTER TABLE ocmer.test_plans DROP COLUMN generated_by_ai;
ALTER TABLE ocmer.test_plans
    ADD COLUMN generated_by_ai boolean GENERATED ALWAYS AS (ai_draft_mode IS NOT NULL) STORED;
