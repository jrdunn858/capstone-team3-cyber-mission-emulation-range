-- Migration 0002: starter data so scenario files have a target template to point at.
-- linux-basic is the Epic 1 Linux target (docker/linux/Dockerfile).
-- ON CONFLICT leaves the row alone if someone already added it by hand.
INSERT INTO ocmer.target_templates (template_key, name, description, architecture_type, target_os_family)
VALUES (
    'linux-basic',
    'Linux basic',
    'Ubuntu container on the isolated ocmer-range network.',
    'Docker_Sandbox',
    'Linux'
)
ON CONFLICT (template_key) DO NOTHING;
