using 'main.bicep'

// Staging environment parameters
param location = 'eastus2'
param environment = 'staging'
param projectPrefix = 'obs'
param aksSystemNodeCount = 2
param aksProcessingNodeCount = 8
param aksProcessingVmSize = 'Standard_D4s_v5'
param ehDedicatedCapacity = 2
param adxSkuName = 'Standard_D13_v2'
param adxNodeCount = 4
param workloadIdentityClientId = ''
param tags = {
  Project: 'HyperscaleObservability'
  Environment: 'staging'
  ManagedBy: 'Bicep'
  CostCenter: 'Eng-Platform'
}
