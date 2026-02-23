// ===========================================================================
// Key Vault Module
// ===========================================================================

param location string
param environment string
param prefix string
param suffix string
param tags object = {}

var vaultName = '${prefix}-kv-${environment}-${suffix}'

resource keyVault 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: vaultName
  location: location
  tags: tags
  properties: {
    sku: {
      family: 'A'
      name: 'premium'
    }
    tenantId: subscription().tenantId
    enableSoftDelete: true
    softDeleteRetentionInDays: 90
    enablePurgeProtection: true
    enableRbacAuthorization: true     // Use RBAC, not access policies
    publicNetworkAccess: environment == 'prod' ? 'Disabled' : 'Enabled'
    networkAcls: environment == 'prod' ? {
      bypass: 'AzureServices'
      defaultAction: 'Deny'
    } : null
  }
}

output vaultName string = keyVault.name
output vaultUri string = keyVault.properties.vaultUri
