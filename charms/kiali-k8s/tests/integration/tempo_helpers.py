"""Test helpers for the Tempo integration tests.

These are slightly modified from https://github.com/canonical/tempo-coordinator-k8s-operator/tree/main/tests/integration
"""

import contextlib
import copy

import jubilant
from minio import Minio

from tests.integration.helpers import CharmDeploymentConfiguration, deploy

TEMPO_COORDINATOR_K8S = CharmDeploymentConfiguration(
    entity_url="tempo-coordinator-k8s",
    application_name="tempo-coordinator-k8s",
    channel="2/edge",
    trust=True,
)

TEMPO_WORKER_K8S = CharmDeploymentConfiguration(
    entity_url="tempo-worker-k8s",
    application_name="tempo-worker-k8s",
    channel="2/edge",
    trust=True,
)

S3_INTEGRATOR = CharmDeploymentConfiguration(
    entity_url="s3-integrator",
    application_name="s3-integrator",
    channel="2/edge",
    revision=157,
    trust=False,
)

MINIO = CharmDeploymentConfiguration(
    entity_url="minio",
    application_name="minio",
    channel="latest/edge",
    trust=True,
)

S3_CREDENTIALS_SECRET_LABEL = "s3-credentials"


@contextlib.contextmanager
def fast_forward(juju: jubilant.Juju):
    """Temporarily speed up update-status hooks to fire every 10s, reverting afterwards.

    Replacement for pytest-operator's ``ops_test.fast_forward()`` context manager.
    """
    old_interval = juju.model_config()["update-status-hook-interval"]
    juju.model_config({"update-status-hook-interval": "10s"})
    try:
        yield
    finally:
        juju.model_config({"update-status-hook-interval": old_interval})


def deploy_monolithic_cluster(juju: jubilant.Juju):
    """Deploy a monolithic tempo cluster."""
    coordinator_name = TEMPO_COORDINATOR_K8S.application_name
    worker_name = TEMPO_WORKER_K8S.application_name
    s3_integrator_name = S3_INTEGRATOR.application_name

    deploy(juju, TEMPO_COORDINATOR_K8S)
    deploy(juju, TEMPO_WORKER_K8S)
    deploy(juju, S3_INTEGRATOR)

    juju.integrate(
        coordinator_name + ":s3", s3_integrator_name + ":s3-credentials"
    )
    juju.integrate(
        coordinator_name + ":tempo-cluster", worker_name + ":tempo-cluster"
    )

    access_key = "minio123"
    secret_key = "minio123"
    bucket_name = "tempo"

    deploy_and_configure_minio(
        s3_integrator=s3_integrator_name,
        access_key=access_key,
        secret_key=secret_key,
        bucket_name=bucket_name,
        juju=juju,
    )
    with fast_forward(juju):
        # successes=30 mirrors the old wait_for_idle(idle_period=30): the ready
        # condition must hold for ~30 consecutive seconds (one poll per second).
        juju.wait(
            lambda status: jubilant.all_active(
                status, coordinator_name, worker_name, s3_integrator_name
            ),
            error=lambda status: jubilant.any_error(
                status, coordinator_name, worker_name, s3_integrator_name
            ),
            timeout=2000,
            successes=30,
        )

    return coordinator_name


def deploy_and_configure_minio(
    s3_integrator, access_key, secret_key, bucket_name, juju: jubilant.Juju
):
    """Deploy and configure minio for tempo."""
    minio_name = MINIO.application_name
    config = {
        "access-key": access_key,
        "secret-key": secret_key,
    }
    minio_with_config = copy.deepcopy(MINIO)
    minio_with_config.config = config

    deploy(juju, minio_with_config)
    juju.wait(
        lambda status: jubilant.all_active(status, minio_name),
        error=lambda status: jubilant.any_error(status, minio_name),
        timeout=2000,
    )
    minio_addr = get_unit_address(juju, minio_name, "0")

    mc_client = Minio(
        f"{minio_addr}:9000",
        access_key=access_key,
        secret_key=secret_key,
        secure=False,
    )

    # create tempo bucket
    found = mc_client.bucket_exists(bucket_name)
    if not found:
        mc_client.make_bucket(bucket_name)

    # configure s3-integrator
    s3_integrator_app_name = S3_INTEGRATOR.application_name

    credentials_secret_id = juju.add_secret(
        name=S3_CREDENTIALS_SECRET_LABEL,
        content={
            "access-key": config.get("access-key"),
            "secret-key": config.get("secret-key"),
        },
    )
    juju.grant_secret(S3_CREDENTIALS_SECRET_LABEL, app=s3_integrator_app_name)

    juju.config(
        s3_integrator,
        {
            "endpoint": f"minio-0.minio-endpoints.{juju.model}.svc.cluster.local:9000",
            "bucket": bucket_name,
            "credentials": credentials_secret_id,
        },
    )


def get_unit_address(juju: jubilant.Juju, app_name, unit_no):
    """Return the address of the unit with the given name and unit number."""
    status = juju.status()
    app = status.apps[app_name]
    if app is None:
        assert False, f"no app exists with name {app_name}"
    unit = app.units.get(f"{app_name}/{unit_no}")
    if unit is None:
        assert False, f"no unit exists in app {app_name} with index {unit_no}"
    return unit.address
