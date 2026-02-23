// ===========================================================================
// ADX Module – Azure Data Explorer
// ===========================================================================

param location string
param environment string
param prefix string
param suffix string
param skuName string = 'Standard_D14_v2'
param nodeCount int = 12
param eventHubsNamespaceName string
param tags object = {}

var clusterName = '${prefix}adx${environment}${suffix}'

resource adxCluster 'Microsoft.Kusto/clusters@2023-08-15' = {
  name: clusterName
  location: location
  tags: tags
  sku: {
    name: skuName
    tier: 'Standard'
    capacity: nodeCount
  }
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    enableStreamingIngest: true
    enablePurge: false
    enableDoubleEncryption: environment == 'prod'
    optimizedAutoscale: {
      isEnabled: true
      minimum: 3
      maximum: 20
      version: 1
    }
    publicNetworkAccess: environment == 'prod' ? 'Disabled' : 'Enabled'
  }
  zones: environment == 'prod' ? ['1', '2', '3'] : []
}

// Observability database
resource obsDatabase 'Microsoft.Kusto/clusters/databases@2023-08-15' = {
  parent: adxCluster
  name: 'observability'
  location: location
  kind: 'ReadWrite'
  properties: {
    softDeletePeriod: 'P90D'
    hotCachePeriod: 'P15D'
  }
}

// Event Hubs data connection for flows
resource flowsDataConnection 'Microsoft.Kusto/clusters/databases/dataConnections@2023-08-15' = {
  parent: obsDatabase
  name: 'network-flows-connection'
  location: location
  kind: 'EventHub'
  properties: {
    eventHubResourceId: resourceId(
      'Microsoft.EventHub/namespaces/eventhubs',
      eventHubsNamespaceName,
      'network-flows'
    )
    consumerGroup: 'adx-ingest-cg'
    tableName: 'NetworkFlows'
    mappingRuleName: 'NetworkFlowsMapping'
    dataFormat: 'JSON'
    managedIdentityResourceId: adxCluster.id
    compression: 'None'
  }
}

output clusterName string = adxCluster.name
output clusterUri string = adxCluster.properties.uri
output dataIngestionUri string = adxCluster.properties.dataIngestionUri
output clusterPrincipalId string = adxCluster.identity.principalId
