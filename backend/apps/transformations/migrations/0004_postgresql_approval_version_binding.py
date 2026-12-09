from django.db import migrations


PROPOSAL_GUARD_SQL = """
CREATE OR REPLACE FUNCTION sdix_guard_transformation_proposal_update()
RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Transformation proposals are retained.'
            USING ERRCODE = '55000';
    END IF;

    IF ROW(
        NEW.organization_id, NEW.dataset_id, NEW.source_version_id,
        NEW.source_inspection_id, NEW.source_artifact_id, NEW.created_by_id,
        NEW.operation, NEW.parameters, NEW.target_scope, NEW.purpose, NEW.risk,
        NEW.source_storage_key, NEW.source_checksum_sha256, NEW.operation_sha256,
        NEW.preview_sha256, NEW.preview, NEW.impact, NEW.created_at
    ) IS DISTINCT FROM ROW(
        OLD.organization_id, OLD.dataset_id, OLD.source_version_id,
        OLD.source_inspection_id, OLD.source_artifact_id, OLD.created_by_id,
        OLD.operation, OLD.parameters, OLD.target_scope, OLD.purpose, OLD.risk,
        OLD.source_storage_key, OLD.source_checksum_sha256, OLD.operation_sha256,
        OLD.preview_sha256, OLD.preview, OLD.impact, OLD.created_at
    ) THEN
        RAISE EXCEPTION 'Approved transformation source identity is immutable.'
            USING ERRCODE = '55000';
    END IF;

    IF (OLD.links_sealed AND NOT NEW.links_sealed)
       OR (NEW.status IS DISTINCT FROM OLD.status
           AND NOT (OLD.status = 'proposed' AND NEW.status = 'withdrawn')) THEN
        RAISE EXCEPTION 'Invalid transformation proposal state transition.'
            USING ERRCODE = '55000';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""

EXECUTION_GUARD_SQL = """
CREATE OR REPLACE FUNCTION sdix_guard_transformation_execution_scope()
RETURNS trigger AS $$
DECLARE
    proposal_scope RECORD;
    decision_scope RECORD;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Transformation execution records are retained.'
            USING ERRCODE = '55000';
    END IF;

    SELECT organization_id, dataset_id, source_version_id, purpose, status, links_sealed
      INTO proposal_scope
      FROM transformations_transformationproposal
     WHERE id = NEW.proposal_id;
    IF NOT FOUND
       OR (TG_OP = 'INSERT' AND proposal_scope.status <> 'proposed')
       OR NOT proposal_scope.links_sealed
       OR NOT EXISTS (
           SELECT 1
             FROM transformations_transformationapproval approval
            WHERE approval.proposal_id = NEW.proposal_id
              AND approval.decision = 'approved'
       ) THEN
        RAISE EXCEPTION 'An approved, sealed transformation proposal is required.'
            USING ERRCODE = '23514';
    END IF;

    SELECT organization_id, dataset_id, dataset_version_id, action, purpose,
           allowed, subject_id
      INTO decision_scope
      FROM policy_policydecision
     WHERE id = NEW.policy_decision_id;
    IF NOT FOUND
       OR decision_scope.organization_id <> proposal_scope.organization_id
       OR decision_scope.dataset_id <> proposal_scope.dataset_id
       OR decision_scope.dataset_version_id <> proposal_scope.source_version_id
       OR decision_scope.action <> 'dataset.transform'
       OR decision_scope.purpose <> proposal_scope.purpose
       OR NOT decision_scope.allowed
       OR decision_scope.subject_id <> NEW.requested_by_id THEN
        RAISE EXCEPTION 'Execution authorization must bind to the approved source version.'
            USING ERRCODE = '23514';
    END IF;

    IF NEW.execution_policy_decision_id IS NOT NULL THEN
        SELECT organization_id, dataset_id, dataset_version_id, action, purpose,
               subject_id
          INTO decision_scope
          FROM policy_policydecision
         WHERE id = NEW.execution_policy_decision_id;
        IF NOT FOUND
           OR decision_scope.organization_id <> proposal_scope.organization_id
           OR decision_scope.dataset_id <> proposal_scope.dataset_id
           OR decision_scope.dataset_version_id <> proposal_scope.source_version_id
           OR decision_scope.action <> 'dataset.transform'
           OR decision_scope.purpose <> proposal_scope.purpose
           OR decision_scope.subject_id <> NEW.requested_by_id THEN
            RAISE EXCEPTION 'Final policy decision must bind to the approved source version.'
                USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""


def install_transform_guard(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(PROPOSAL_GUARD_SQL)
        cursor.execute(
            "CREATE TRIGGER transformations_proposal_immutable_source "
            "BEFORE UPDATE OR DELETE ON transformations_transformationproposal "
            "FOR EACH ROW EXECUTE FUNCTION sdix_guard_transformation_proposal_update()"
        )
        cursor.execute(EXECUTION_GUARD_SQL)
        cursor.execute(
            "CREATE TRIGGER transformations_execution_scope_guard "
            "BEFORE INSERT OR UPDATE OR DELETE ON transformations_transformationexecution "
            "FOR EACH ROW EXECUTE FUNCTION sdix_guard_transformation_execution_scope()"
        )
        cursor.execute(
            "CREATE TRIGGER transformations_approval_append_only "
            "BEFORE UPDATE OR DELETE ON transformations_transformationapproval "
            "FOR EACH ROW EXECUTE FUNCTION sdix_reject_append_only_mutation()"
        )


def remove_transform_guard(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(
            "DROP TRIGGER IF EXISTS transformations_approval_append_only "
            "ON transformations_transformationapproval"
        )
        cursor.execute(
            "DROP TRIGGER IF EXISTS transformations_execution_scope_guard "
            "ON transformations_transformationexecution"
        )
        cursor.execute(
            "DROP TRIGGER IF EXISTS transformations_proposal_immutable_source "
            "ON transformations_transformationproposal"
        )
        cursor.execute("DROP FUNCTION IF EXISTS sdix_guard_transformation_execution_scope()")
        cursor.execute("DROP FUNCTION IF EXISTS sdix_guard_transformation_proposal_update()")


class Migration(migrations.Migration):
    dependencies = [
        ("audit", "0003_postgresql_append_only"),
        ("policy", "0007_postgresql_append_only"),
        ("transformations", "0003_outbox_publication_and_storage_ledger"),
    ]

    operations = [
        migrations.RunPython(
            install_transform_guard,
            remove_transform_guard,
        )
    ]