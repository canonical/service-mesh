data "juju_model" "istio_beacon_model" {
  name  = var.model
  owner = "admin"
}

module "istio_beacon" {
  source     = "../../../../../charms/istio-beacon-k8s/terraform"
  model_uuid = data.juju_model.istio_beacon_model.uuid
  channel    = var.channel
  config     = var.config
}
