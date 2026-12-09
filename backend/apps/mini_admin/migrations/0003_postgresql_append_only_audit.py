from django.db import migrations


FUNCTION_NAME = "sdix_reject_mini_admin_audit_mutation"
TRIGGER_NAME = "mini_admin_audit_no_update_delete"

FUNCTION_SQL = f"""
CREATE OR REPLACE FUNCTION {FUNCTION_NAME}()
RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Mini Admin audit history cannot be changed.'
        USING ERRCODE = '55000';
END;
$$ LANGUAGE plpgsql
"""


def _audit_table(apps):
    """Resolve the audit table from migration state rather than a guess."""
    model = apps.get_model("mini_admin", "MiniAdminAuditLog")
    return model._meta.db_table


def install_mini_admin_audit_guard(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    table = _audit_table(apps)
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(FUNCTION_SQL)
        cursor.execute(
            f'CREATE TRIGGER {TRIGGER_NAME} '
            f'BEFORE UPDATE OR DELETE ON "{table}" '
            f"FOR EACH ROW EXECUTE FUNCTION {FUNCTION_NAME}()"
        )


def remove_mini_admin_audit_guard(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    table = _audit_table(apps)
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(
            f'DROP TRIGGER IF EXISTS {TRIGGER_NAME} ON "{table}"'
        )
        cursor.execute(f"DROP FUNCTION IF EXISTS {FUNCTION_NAME}()")


class Migration(migrations.Migration):
    dependencies = [("mini_admin", "0002_create_groups")]

    operations = [
        migrations.RunPython(
            install_mini_admin_audit_guard,
            remove_mini_admin_audit_guard,
        )
    ]
