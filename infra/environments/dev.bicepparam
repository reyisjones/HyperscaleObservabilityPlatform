using 'main.bicep'

// Development environment parameters
param location = 'eastus2'
param environment = 'dev'
param projectPrefix = 'obs'
param aksSystemNodeCount = 1
param aksProcessingNodeCount = 3
param aksProcessingVmSize = 'Standard_D4s_v5'
param ehDedicatedCapacity = 1
param adxSkuName = 'Standard_D11_v2'
param adxNodeCount = 2
param workloadIdentityClientId = ''
param tags = {
  Project: 'HyperscaleObservability'
  Environment: 'dev'
  ManagedBy: 'Bicep'
  CostCenter: 'Eng-Platform'
}
