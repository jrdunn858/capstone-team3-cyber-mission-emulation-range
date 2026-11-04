-- Migration 0005: a test plan's approval decision (5.5.1).
-- An AI-drafted scenario waits for a person to approve it before it can run (Epic 3,
-- 3.4), and a rejected one must never run. 0001's human_approved can only say yes or
-- no, so it can't tell a draft waiting for review from a rejected one, and it doesn't
-- record who decided. approval_status takes its place:
--   pending_approval  saved, waiting for a person to approve or reject it
--   approved          can be run
--   rejected          can never be run
-- The names follow Epic 3's approval workflow (3.4.1), which can add states in a later
-- migration. Every plan saved so far is approved, since human_approved defaulted to TRUE.

ALTER TABLE ocmer.test_plans
    ADD COLUMN approval_status varchar(20) NOT NULL DEFAULT 'approved',
    -- Who approved or rejected the plan, when and why. A scenario a person wrote and
    -- saved is approved without a review, so it has no decision.
    ADD COLUMN approval_decided_by varchar(100),
    ADD COLUMN approval_decided_at timestamptz,
    ADD COLUMN approval_reason text;

-- A plan saved as not approved waits for a review instead of becoming runnable.
UPDATE ocmer.test_plans SET approval_status = 'pending_approval' WHERE NOT human_approved;

ALTER TABLE ocmer.test_plans
    ADD CONSTRAINT test_plans_approval_status_valid
        CHECK (approval_status IN ('pending_approval', 'approved', 'rejected')),
    -- Who and when come together, and a reason only with them. A plan waiting for
    -- review has no decision yet, and a rejection always says why.
    ADD CONSTRAINT test_plans_approval_decision_consistent CHECK (
        (approval_decided_by IS NULL) = (approval_decided_at IS NULL)
        AND (approval_reason IS NULL OR approval_decided_at IS NOT NULL)
        AND CASE approval_status
            WHEN 'pending_approval' THEN approval_decided_at IS NULL
            WHEN 'rejected' THEN approval_reason IS NOT NULL
            ELSE TRUE
        END
    ),
    ADD CONSTRAINT test_plans_approval_decided_by_nonempty
        CHECK (approval_decided_by IS NULL OR btrim(approval_decided_by) <> ''),
    ADD CONSTRAINT test_plans_approval_reason_nonempty
        CHECK (approval_reason IS NULL OR btrim(approval_reason) <> '');

-- human_approved stays for the spec, but now follows approval_status, so the two can't disagree.
ALTER TABLE ocmer.test_plans DROP COLUMN human_approved;
ALTER TABLE ocmer.test_plans
    ADD COLUMN human_approved boolean GENERATED ALWAYS AS (approval_status = 'approved') STORED;
