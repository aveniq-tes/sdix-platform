from django.db import migrations


TABLES = (
    "policy_accessgrant",
    "policy_grantevent",
    "policy_policydecision",
    "policy_policychangesimulation",
)
FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION sdix_reject_policy_history_mutation()
RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Policy history cannot be changed.'
        USING ERRCODE = '55000';
END;
$$ LANGUAGE plpgsql
"""


def install_policy_history_guards(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(FUNCTION_SQL)
        for table in TABLES:
            cursor.execute(
                f"CREATE TRIGGER {table}_no_update_delete "
                f"BEFORE UPDATE OR DELETE ON {table} "
                "FOR EACH ROW EXECUTE FUNCTION sdix_reject_policy_history_mutation()"
            )


def remove_policy_history_guards(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    with schema_editor.connection.cursor() as cursor:
        for table in TABLES:
            cursor.execute(
                f"DROP TRIGGER IF EXISTS {table}_no_update_delete ON {table}"
            )
        cursor.execute("DROP FUNCTION IF EXISTS sdix_reject_policy_history_mutation()")


class Migration(migrations.Migration):
    dependencies = [
        ("audit", "0003_postgresql_append_only"),
        ("policy", "0006_grant_base_manager_options"),
    ]

    operations = [
        migrations.RunPython(
            install_policy_history_guards,
            remove_policy_history_guards,
        )
    ]