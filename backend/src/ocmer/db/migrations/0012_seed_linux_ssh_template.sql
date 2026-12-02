-- Migration 0012: the linux-ssh target template (1.8.5), so scenarios can name it.
-- linux-ssh is the Linux target with an OpenSSH server (docker/linux-ssh/Dockerfile). Its target
-- type is in backend/src/ocmer/services/target_types.py, and a test keeps that catalog and this
-- table the same. 0010 and 0011 are left to work that was in progress at the same time (3.7, 2.6.4);
-- the runner applies any missing migration, whatever its number.
-- ON CONFLICT leaves the row alone if someone already added it by hand.
INSERT INTO ocmer.target_templates (template_key, name, description, architecture_type, target_os_family)
VALUES (
    'linux-ssh',
    'Linux with an SSH server',
    'The Linux basic target with an OpenSSH server on port 22, on the isolated range network. The baseline profile turns password login off, and lab turns it on.',
    'Docker_Sandbox',
    'Linux'
)
ON CONFLICT (template_key) DO NOTHING;
