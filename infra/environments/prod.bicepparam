using 'main.bicep'

// Production environment parameters
param location = 'eastus2'
param environment = 'prod'
param projectPrefix = 'obs'
param aksSystemNodeCount = 3
param aksProcessingNodeCount = 20
param aksProcessingVmSize = 'Standard_D8s_v5'
param ehDedicatedCapacity = 4
param adxSkuName = 'Standard_D14_v2'
param adxNodeCount = 12
// workloadIdentityClientId set via CI/CD pipeline secret
param workloadIdentityClientId = ''
param tags = {
  Project: 'HyperscaleObservability'
  Environment: 'prod'
  ManagedBy: 'Bicep'
  CostCenter: 'Eng-Platform'
  DataClassification: 'Confidential'
}
