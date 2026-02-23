// ===========================================================================
// Monitoring Module – Azure Monitor, Managed Prometheus, Grafana
// ===========================================================================

param location string
param environment string
param prefix string
param suffix string
param aksClusterName string
param tags object = {}

var workspaceName = '${prefix}-law-${environment}-${suffix}'
var grafanaName = '${prefix}-grafana-${environment}-${suffix}'
var prometheusWorkspaceName = '${prefix}-prom-${environment}-${suffix}'

// Log Analytics Workspace
resource logAnalytics 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: workspaceName
  location: location
  tags: tags
  properties: {
    sku: {
      name: 'PerGB2018'
    }
    retentionInDays: environment == 'prod' ? 90 : 30
    features: {
      enableLogAccessUsingOnlyResourcePermissions: true
    }
    workspaceCapping: {
      dailyQuotaGb: environment == 'prod' ? -1 : 5  // -1 = unlimited in prod
    }
  }
}

// Azure Monitor Managed Prometheus
resource prometheusWorkspace 'microsoft.monitor/accounts@2023-04-03' = {
  name: prometheusWorkspaceName
  location: location
  tags: tags
}

// Azure Managed Grafana
resource grafana 'Microsoft.Dashboard/grafana@2023-09-01' = {
  name: grafanaName
  location: location
  tags: tags
  sku: {
    name: environment == 'prod' ? 'Standard' : 'Essential'
  }
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    grafanaIntegrations: {
      azureMonitorWorkspaceIntegrations: [
        {
          azureMonitorWorkspaceResourceId: prometheusWorkspace.id
        }
      ]
    }
    deterministicOutboundIP: 'Enabled'
    zoneRedundancy: environment == 'prod' ? 'Enabled' : 'Disabled'
  }
}

output logAnalyticsWorkspaceId string = logAnalytics.id
output logAnalyticsWorkspaceName string = logAnalytics.name
output prometheusWorkspaceId string = prometheusWorkspace.id
output grafanaEndpoint string = grafana.properties.endpoint
output grafanaPrincipalId string = grafana.identity.principalId
