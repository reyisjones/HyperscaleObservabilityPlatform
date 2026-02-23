// ===========================================================================
// Hyperscale Observability Platform – Root Bicep Deployment
// ===========================================================================
// Deploy with:
//   az deployment sub create \
//     --location eastus2 \
//     --template-file infra/main.bicep \
//     --parameters infra/environments/dev.bicepparam
// ===========================================================================

targetScope = 'subscription'

// ---------------------------------------------------------------------------
// Parameters
// ---------------------------------------------------------------------------

@description('Azure region for the deployment')
param location string = 'eastus2'

@description('Deployment environment (dev | staging | prod)')
@allowed(['dev', 'staging', 'prod'])
param environment string = 'dev'

@description('Project prefix used for resource naming')
@maxLength(8)
param projectPrefix string = 'obs'

@description('AKS node count for the system node pool')
param aksSystemNodeCount int = 3

@description('AKS node count for the processing node pool')
param aksProcessingNodeCount int = 20

@description('AKS node VM size for processing')
param aksProcessingVmSize string = 'Standard_D8s_v5'

@description('Number of Event Hubs Dedicated Capacity Units')
param ehDedicatedCapacity int = 4

@description('ADX cluster SKU name')
param adxSkuName string = 'Standard_D14_v2'

@description('ADX cluster node count')
param adxNodeCount int = 12

@description('Managed identity client ID for workload identity')
param workloadIdentityClientId string = ''

@description('Tags applied to all resources')
param tags object = {
  Project: 'HyperscaleObservability'
  Environment: environment
  ManagedBy: 'Bicep'
}

// ---------------------------------------------------------------------------
// Variables
// ---------------------------------------------------------------------------

var resourceGroupName = 'rg-${projectPrefix}-${environment}-${location}'
var uniqueSuffix = uniqueString(subscription().subscriptionId, location, environment)
var shortSuffix = substring(uniqueSuffix, 0, 6)

// ---------------------------------------------------------------------------
// Resource Group
// ---------------------------------------------------------------------------

resource rg 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: resourceGroupName
  location: location
  tags: tags
}

// ---------------------------------------------------------------------------
// Modules
// ---------------------------------------------------------------------------

module networking 'modules/network.bicep' = {
  name: 'networking'
  scope: rg
  params: {
    location: location
    environment: environment
    prefix: projectPrefix
    tags: tags
  }
}

module keyVault 'modules/keyvault.bicep' = {
  name: 'keyVault'
  scope: rg
  params: {
    location: location
    environment: environment
    prefix: projectPrefix
    suffix: shortSuffix
    tags: tags
  }
}

module aks 'modules/aks.bicep' = {
  name: 'aks'
  scope: rg
  params: {
    location: location
    environment: environment
    prefix: projectPrefix
    suffix: shortSuffix
    subnetId: networking.outputs.aksSubnetId
    systemNodeCount: aksSystemNodeCount
    processingNodeCount: aksProcessingNodeCount
    processingVmSize: aksProcessingVmSize
    workloadIdentityClientId: workloadIdentityClientId
    tags: tags
  }
}

module eventHubs 'modules/eventhubs.bicep' = {
  name: 'eventHubs'
  scope: rg
  params: {
    location: location
    environment: environment
    prefix: projectPrefix
    suffix: shortSuffix
    dedicatedCapacity: ehDedicatedCapacity
    tags: tags
  }
}

module adx 'modules/adx.bicep' = {
  name: 'adx'
  scope: rg
  params: {
    location: location
    environment: environment
    prefix: projectPrefix
    suffix: shortSuffix
    skuName: adxSkuName
    nodeCount: adxNodeCount
    eventHubsNamespaceName: eventHubs.outputs.namespaceName
    tags: tags
  }
}

module storage 'modules/storage.bicep' = {
  name: 'storage'
  scope: rg
  params: {
    location: location
    environment: environment
    prefix: projectPrefix
    suffix: shortSuffix
    tags: tags
  }
}

module monitoring 'modules/monitoring.bicep' = {
  name: 'monitoring'
  scope: rg
  params: {
    location: location
    environment: environment
    prefix: projectPrefix
    suffix: shortSuffix
    aksClusterName: aks.outputs.clusterName
    tags: tags
  }
}

// ---------------------------------------------------------------------------
// Outputs
// ---------------------------------------------------------------------------

output resourceGroupName string = rg.name
output aksClusterName string = aks.outputs.clusterName
output eventHubsNamespace string = eventHubs.outputs.namespaceName
output adxClusterUri string = adx.outputs.clusterUri
output storageAccountName string = storage.outputs.accountName
output keyVaultName string = keyVault.outputs.vaultName
output grafanaEndpoint string = monitoring.outputs.grafanaEndpoint
