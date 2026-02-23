// ===========================================================================
// Event Hubs Module – Azure Event Hubs Dedicated/Premium
// ===========================================================================

param location string
param environment string
param prefix string
param suffix string
param dedicatedCapacity int = 4
param tags object = {}

var namespaceName = '${prefix}-ehns-${environment}-${suffix}'
var tracesHubName = 'traces-raw'
var metricsHubName = 'metrics-raw'
var logsHubName = 'logs-raw'
var flowsHubName = 'network-flows'
var controlHubName = 'control-signals'

// Premium tier provides 99.99% SLA and private endpoints
resource eventHubsNamespace 'Microsoft.EventHub/namespaces@2024-01-01' = {
  name: namespaceName
  location: location
  tags: tags
  sku: {
    name: environment == 'prod' ? 'Premium' : 'Standard'
    tier: environment == 'prod' ? 'Premium' : 'Standard'
    capacity: dedicatedCapacity
  }
  properties: {
    isAutoInflateEnabled: environment != 'prod'
    maximumThroughputUnits: environment != 'prod' ? 40 : null
    zoneRedundant: true
    minimumTlsVersion: '1.2'
    disableLocalAuth: false  // Enable for production with Managed Identity only
  }
}

// Event Hubs (topics)
resource tracesHub 'Microsoft.EventHub/namespaces/eventhubs@2024-01-01' = {
  parent: eventHubsNamespace
  name: tracesHubName
  properties: {
    partitionCount: 32
    messageRetentionInDays: 1
    status: 'Active'
  }
}

resource metricsHub 'Microsoft.EventHub/namespaces/eventhubs@2024-01-01' = {
  parent: eventHubsNamespace
  name: metricsHubName
  properties: {
    partitionCount: 16
    messageRetentionInDays: 1
    status: 'Active'
  }
}

resource logsHub 'Microsoft.EventHub/namespaces/eventhubs@2024-01-01' = {
  parent: eventHubsNamespace
  name: logsHubName
  properties: {
    partitionCount: 32
    messageRetentionInDays: 1
    status: 'Active'
  }
}

resource flowsHub 'Microsoft.EventHub/namespaces/eventhubs@2024-01-01' = {
  parent: eventHubsNamespace
  name: flowsHubName
  properties: {
    partitionCount: 64
    messageRetentionInDays: 3
    status: 'Active'
  }
}

resource controlHub 'Microsoft.EventHub/namespaces/eventhubs@2024-01-01' = {
  parent: eventHubsNamespace
  name: controlHubName
  properties: {
    partitionCount: 4
    messageRetentionInDays: 7
    status: 'Active'
  }
}

// Consumer groups
resource processingCg 'Microsoft.EventHub/namespaces/eventhubs/consumergroups@2024-01-01' = {
  parent: flowsHub
  name: 'processing-cg'
}

resource attributionCg 'Microsoft.EventHub/namespaces/eventhubs/consumergroups@2024-01-01' = {
  parent: flowsHub
  name: 'attribution-cg'
}

// Diagnostic settings
resource diagnostics 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'eh-diagnostics'
  scope: eventHubsNamespace
  properties: {
    logs: [
      {
        category: 'OperationalLogs'
        enabled: true
        retentionPolicy: { days: 30, enabled: true }
      }
    ]
    metrics: [
      {
        category: 'AllMetrics'
        enabled: true
        retentionPolicy: { days: 30, enabled: true }
      }
    ]
  }
}

output namespaceName string = eventHubsNamespace.name
output tracesHubName string = tracesHub.name
output flowsHubName string = flowsHub.name
output controlHubName string = controlHub.name
output namespaceResourceId string = eventHubsNamespace.id
