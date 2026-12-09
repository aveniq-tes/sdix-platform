from django.db import migrations


FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION sdix_reject_append_only_mutation()
RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Append-only history cannot be changed.'
        USING ERRCODE = '55000';
END;
$$ LANGUAGE plpgsql
"""

CREATE_TRIGGER_SQL = """
CREATE TRIGGER audit_auditevent_no_update_delete
BEFORE UPDATE OR DELETE ON audit_auditevent
FOR EACH ROW EXECUTE FUNCTION sdix_reject_append_only_mutation()
"""

DROP_ROW_TRIGGER_SQL = "DROP TRIGGER IF EXISTS audit_auditevent_no_update_delete ON audit_auditevent"
DROP_FUNCTION_SQL = "DROP FUNCTION IF EXISTS sdix_reject_append_only_mutation()"


def install_audit_history_guards(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(FUNCTION_SQL)
        cursor.execute(CREATE_TRIGGER_SQL)


def remove_audit_history_guards(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(DROP_ROW_TRIGGER_SQL)
        cursor.execute(DROP_FUNCTION_SQL)


class Migration(migrations.Migration):
    dependencies = [("audit", "0002_alter_auditevent_options")]

    operations = [
        migrations.RunPython(
            install_audit_history_guards,
            remove_audit_history_guards,
        )
    ]