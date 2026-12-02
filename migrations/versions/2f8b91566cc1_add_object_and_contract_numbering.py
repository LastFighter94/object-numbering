"""Add object and contract numbering"""
from secrets import token_hex

from alembic import op
import sqlalchemy as sa


revision = '2f8b91566cc1'
down_revision = '0002'
branch_labels = None
depends_on = None

def upgrade():
    signature = op.create_table(
        "numbering_signature",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("secret", sa.String(64), nullable=False),
    )
    op.bulk_insert(signature, [{"id": 1, "secret": token_hex(32)}])
    op.create_table('numbering_codes',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('tenant', sa.String(length=160), nullable=False),
        sa.Column('kind', sa.String(length=12), nullable=False),
        sa.Column('name', sa.String(length=100), nullable=False),
        sa.Column('code', sa.String(length=20), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('tenant', 'kind', 'code', name='uq_numbering_code')
    )
    op.create_table('numbering_objects',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('tenant', sa.String(length=160), nullable=False),
        sa.Column('number', sa.Integer(), nullable=False),
        sa.Column('title', sa.String(length=200), nullable=False),
        sa.Column('responsible_id', sa.Integer(), nullable=False),
        sa.Column('author_id', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=6), nullable=False),
        sa.Column('request_id', sa.String(length=36), nullable=True),
        sa.Column('project_id', sa.String(length=36), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('tenant', 'author_id', 'request_id', name='uq_numbering_object_request'),
        sa.UniqueConstraint('tenant', 'id', name='uq_numbering_object_tenant_id'),
        sa.UniqueConstraint('tenant', 'number', name='uq_numbering_object_number')
    )
    with op.batch_alter_table('numbering_objects', schema=None) as batch_op:
        batch_op.create_index('ix_numbering_object_proposal', ['tenant', 'status', 'responsible_id', 'number'], unique=False)

    op.create_table('numbering_settings',
        sa.Column('tenant', sa.String(length=160), nullable=False),
        sa.Column('scope', sa.String(length=12), nullable=False),
        sa.Column('start_number', sa.Integer(), nullable=False),
        sa.Column('contract_format', sa.String(length=12), nullable=False),
        sa.PrimaryKeyConstraint('tenant')
    )
    op.create_table('numbering_contracts',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('tenant', sa.String(length=160), nullable=False),
        sa.Column('object_id', sa.Integer(), nullable=False),
        sa.Column('author_id', sa.Integer(), nullable=False),
        sa.Column('request_id', sa.String(length=36), nullable=False),
        sa.Column('title', sa.String(length=200), nullable=False),
        sa.Column('number', sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(['tenant', 'object_id'], ['numbering_objects.tenant', 'numbering_objects.id'], name='fk_numbering_contract_object'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('tenant', 'author_id', 'request_id', name='uq_numbering_contract_request')
    )
    with op.batch_alter_table('numbering_contracts', schema=None) as batch_op:
        batch_op.create_index('ix_numbering_contract_object', ['tenant', 'object_id'], unique=False)


def downgrade():
    with op.batch_alter_table('numbering_contracts', schema=None) as batch_op:
        batch_op.drop_index('ix_numbering_contract_object')

    op.drop_table('numbering_contracts')
    op.drop_table('numbering_settings')
    with op.batch_alter_table('numbering_objects', schema=None) as batch_op:
        batch_op.drop_index('ix_numbering_object_proposal')

    op.drop_table('numbering_objects')
    op.drop_table('numbering_codes')
    op.drop_table('numbering_signature')
