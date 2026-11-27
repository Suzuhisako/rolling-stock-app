import os
import vertexai
from vertexai import agent_engines
from vertexai.agent_engines import AdkApp
from rolling_stock_agent.agent import root_agent

PROJECT_ID = os.environ.get("GOOGLE_CLOUD_PROJECT", "commanding-fact-481507-n7")
LOCATION = os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1")
STAGING_BUCKET = os.environ.get("STAGING_BUCKET", "gs://rolling-stock-agent-staging-1040851497776t")

vertexai.init(
    project=PROJECT_ID,
    location=LOCATION,
    staging_bucket=STAGING_BUCKET,
)

app = AdkApp(
    agent=root_agent,
    enable_tracing=True,
)

remote_app = agent_engines.create(
    agent_engine=app,
    requirements=[
        "google-cloud-aiplatform[adk,agent_engines]",
        "google-genai",
        "google-cloud-firestore",
    ],
    extra_packages=["./rolling_stock_agent"],
    display_name="rolling-stock-agent",
)

print("DEPLOYED_RESOURCE_NAME:", remote_app.resource_name)