"""MCP server: lets an AI agent (e.g. Claude Desktop) search the collected postings.

Only public posting data is exposed. Every tool opens its own read-only connection with the
rights of `radar_agent`, which can read the `agent` views and nothing else. Applications, mails
and the private profile are out of reach, because whatever a tool returns is sent to the
agent's (cloud) model.
"""

from datetime import UTC, datetime, timedelta
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from radar.agent import queries
from radar.agent.queries import (
    CompanyCount,
    JobDetail,
    JobKind,
    JobSummary,
    NewJobs,
    Remote,
    SkillTrends,
    Topic,
)

INSTRUCTIONS = """\
Internship Radar collects internship and working-student postings from the public career sites \
of tech companies, mostly in Germany. Postings are enriched by an LLM (job kind, topic, start \
date, required skills). Use search_jobs to find postings, get_job for the full posting, \
new_jobs_since for what changed, skill_trends for the most requested skills and list_companies \
for the watched companies. All data is read-only. Always link the posting URL in answers."""

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)

Limit = Annotated[int, Field(ge=1, le=queries.MAX_LIMIT, description="Maximum number of rows.")]


def build_server(database_url: str) -> MCPServer:
    """The server with all tools; `database_url` is the normal radar database."""
    server = MCPServer("internship-radar", instructions=INSTRUCTIONS)

    @server.tool(annotations=READ_ONLY)
    def search_jobs(
        text: Annotated[str | None, Field(description="Part of the title or company.")] = None,
        company: Annotated[str | None, Field(description="Part of the company name.")] = None,
        skill: Annotated[
            str | None, Field(description="Skill name, e.g. 'Python' (must or nice to have).")
        ] = None,
        place: Annotated[
            str | None, Field(description="City or German state, e.g. 'Köln', 'Bayern'.")
        ] = None,
        job_kind: JobKind | None = None,
        topic: Topic | None = None,
        remote: Remote | None = None,
        include_closed: Annotated[
            bool, Field(description="Also postings that are no longer online.")
        ] = False,
        limit: Limit = 20,
    ) -> list[JobSummary]:
        """Search postings by text, company, skill, place, kind and topic; newest first."""
        with queries.agent_connection(database_url) as conn:
            return queries.search_jobs(
                conn,
                text=text,
                company=company,
                skill=skill,
                place=place,
                job_kind=job_kind,
                topic=topic,
                remote=remote,
                include_closed=include_closed,
                limit=limit,
            )

    @server.tool(annotations=READ_ONLY)
    def get_job(
        job_id: Annotated[int, Field(description="job_id from search results.")],
    ) -> JobDetail:
        """One posting with its required skills, dates and description text."""
        with queries.agent_connection(database_url) as conn:
            return queries.job(conn, job_id)

    @server.tool(annotations=READ_ONLY)
    def new_jobs_since(
        days: Annotated[int, Field(ge=1, le=90, description="Look back this many days.")] = 7,
        limit: Limit = 50,
    ) -> NewJobs:
        """Postings that appeared and postings that were closed in the last `days` days."""
        since = datetime.now(UTC) - timedelta(days=days)
        with queries.agent_connection(database_url) as conn:
            return queries.new_jobs_since(conn, since, limit)

    @server.tool(annotations=READ_ONLY)
    def skill_trends(
        job_kind: JobKind | None = None, topic: Topic | None = None, limit: Limit = 25
    ) -> SkillTrends:
        """Skills most often required by open postings, with must/nice counts and share."""
        with queries.agent_connection(database_url) as conn:
            return queries.skill_trends(conn, job_kind=job_kind, topic=topic, limit=limit)

    @server.tool(annotations=READ_ONLY)
    def list_companies() -> list[CompanyCount]:
        """Watched companies with their number of open postings."""
        with queries.agent_connection(database_url) as conn:
            return queries.companies(conn)

    return server
