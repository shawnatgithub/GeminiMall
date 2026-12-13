"""plan revisions, adjudications and release pointers

Revision ID: 0004
Revises: 0003
"""
from alembic import op
import sqlalchemy as sa


revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('plan_revisions',
    sa.Column('revision_id', sa.String(length=16), nullable=False),
    sa.Column('project_id', sa.String(length=64), nullable=False),
    sa.Column('floor', sa.String(length=8), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('source_dxf', sa.String(length=256), nullable=False),
    sa.Column('dxf_sha256', sa.String(length=64), nullable=False),
    sa.Column('drawn_date', sa.String(length=32), nullable=True),
    sa.Column('packaged_by', sa.String(length=64), nullable=True),
    sa.Column('zone_count', sa.Integer(), nullable=False),
    sa.Column('geom_hashes', sa.JSON(), nullable=False),
    sa.Column('files', sa.JSON(), nullable=False),
    sa.Column('package_path', sa.String(length=512), nullable=False),
    sa.Column('confirmed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_by', sa.String(length=64), nullable=True),
    sa.PrimaryKeyConstraint('revision_id')
    )
    op.create_index(op.f('ix_plan_revisions_floor'), 'plan_revisions', ['floor'], unique=False)
    op.create_index(op.f('ix_plan_revisions_project_id'), 'plan_revisions', ['project_id'], unique=False)
    op.create_index(op.f('ix_plan_revisions_status'), 'plan_revisions', ['status'], unique=False)
    op.create_table('space_adjudications',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('revision_id', sa.String(length=16), nullable=False),
    sa.Column('zone_serial', sa.String(length=32), nullable=False),
    sa.Column('space_uid', sa.String(length=36), nullable=True),
    sa.Column('cad_code', sa.String(length=64), nullable=True),
    sa.Column('proposed_space_code', sa.String(length=32), nullable=True),
    sa.Column('proposed_leasing_code', sa.String(length=16), nullable=True),
    sa.Column('outcome', sa.String(length=24), nullable=False),
    sa.Column('adjudicated_by', sa.String(length=64), nullable=True),
    sa.Column('adjudicated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('project_id', sa.String(length=64), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_by', sa.String(length=64), nullable=True),
    sa.ForeignKeyConstraint(['revision_id'], ['plan_revisions.revision_id'], ),
    sa.ForeignKeyConstraint(['space_uid'], ['spaces.space_uid'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('revision_id', 'zone_serial', name='uq_adj_serial'),
    sa.UniqueConstraint('revision_id', 'space_uid', name='uq_adj_uid')
    )
    op.create_index(op.f('ix_space_adjudications_revision_id'), 'space_adjudications', ['revision_id'], unique=False)
    op.create_index(op.f('ix_space_adjudications_space_uid'), 'space_adjudications', ['space_uid'], unique=False)
    op.create_index(op.f('ix_space_adjudications_project_id'), 'space_adjudications', ['project_id'], unique=False)
    op.create_table('floor_release_pointers',
    sa.Column('project_id', sa.String(length=64), nullable=False),
    sa.Column('floor', sa.String(length=8), nullable=False),
    sa.Column('revision_id', sa.String(length=16), nullable=False),
    sa.Column('artifact_path', sa.String(length=512), nullable=False),
    sa.Column('published_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['revision_id'], ['plan_revisions.revision_id'], ),
    sa.PrimaryKeyConstraint('project_id', 'floor')
    )
    op.create_index(op.f('ix_floor_release_pointers_revision_id'), 'floor_release_pointers', ['revision_id'], unique=False)
    op.create_table('floor_baselines',
    sa.Column('project_id', sa.String(length=64), nullable=False),
    sa.Column('floor', sa.String(length=8), nullable=False),
    sa.Column('revision_id', sa.String(length=16), nullable=False),
    sa.Column('confirmed_by', sa.String(length=64), nullable=False),
    sa.Column('confirmed_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('note', sa.Text(), nullable=True),
    sa.ForeignKeyConstraint(['revision_id'], ['plan_revisions.revision_id'], ),
    sa.PrimaryKeyConstraint('project_id', 'floor')
    )
    op.create_index(op.f('ix_floor_baselines_revision_id'), 'floor_baselines', ['revision_id'], unique=False)


def downgrade():
    # 措辞与 0003 保持一致: test_restored_copy_..._rejects_schema_downgrade 会 downgrade -1,
    # 也就是命中"当前 HEAD"这一条的 downgrade(), 断言的正是这句话。
    raise RuntimeError("Destructive downgrade is disabled; rehearse compatible application rollback on a restored copy")
