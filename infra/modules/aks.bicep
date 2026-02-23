// ===========================================================================
// AKS Module – Azure Kubernetes Service
// ===========================================================================

param location string
param environment string
param prefix string
param suffix string
param subnetId string
param systemNodeCount int = 3
param processingNodeCount int = 20
param processingVmSize string = 'Standard_D8s_v5'
param workloadIdentityClientId string = ''
param tags object = {}

var clusterName = '${prefix}-aks-${environment}-${suffix}'

resource aks 'Microsoft.ContainerService/managedClusters@2024-07-01' = {
  name: clusterName
  location: location
  tags: tags
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    dnsPrefix: '${prefix}-${environment}-${suffix}'
    enableRBAC: true

    // OIDC + Workload Identity Federation
    oidcIssuerProfile: {
      enabled: true
    }
    securityProfile: {
      workloadIdentity: {
        enabled: true
      }
    }

    // Network: Azure CNI for performance
    networkProfile: {
      networkPlugin: 'azure'
      networkPolicy: 'azure'
      loadBalancerSku: 'standard'
      outboundType: 'loadBalancer'
    }

    // System node pool
    agentPoolProfiles: [
      {
        name: 'system'
        count: systemNodeCount
        vmSize: 'Standard_D4s_v5'
        osType: 'Linux'
        osDiskSizeGB: 100
        mode: 'System'
        type: 'VirtualMachineScaleSets'
        enableAutoScaling: true
        minCount: 1
        maxCount: 5
        vnetSubnetID: subnetId
        nodeTaints: ['CriticalAddonsOnly=true:NoSchedule']
        upgradeSettings: {
          maxSurge: '25%'
        }
      }
      {
        name: 'processing'
        count: processingNodeCount
        vmSize: processingVmSize
        osType: 'Linux'
        osDiskSizeGB: 200
        mode: 'User'
        type: 'VirtualMachineScaleSets'
        enableAutoScaling: true
        minCount: 3
        maxCount: 50
        vnetSubnetID: subnetId
        nodeLabels: {
          role: 'processing'
        }
        upgradeSettings: {
          maxSurge: '25%'
        }
      }
    ]

    // Add-ons
    addonProfiles: {
      keyvaultSecretsProvider: {
        enabled: true
        config: {
          enableSecretRotation: 'true'
          rotationPollInterval: '2m'
        }
      }
      azureKeyvaultSecretsProvider: {
        enabled: true
      }
    }

    // Auto-upgrade
    autoUpgradeProfile: {
      upgradeChannel: environment == 'prod' ? 'stable' : 'rapid'
    }

    // Monitoring
    azureMonitorProfile: {
      metrics: {
        enabled: true
      }
    }
  }
}

// KEDA add-on for event-driven autoscaling
resource kedaExtension 'Microsoft.KubernetesConfiguration/extensions@2023-05-01' = {
  name: 'keda'
  scope: aks
  properties: {
    extensionType: 'Microsoft.KEDA'
    autoUpgradeMinorVersion: true
    releaseTrain: 'Stable'
  }
}

output clusterName string = aks.name
output clusterFqdn string = aks.properties.fqdn
output oidcIssuerUrl string = aks.properties.oidcIssuerProfile.issuerURL
output kubeletIdentityObjectId string = aks.properties.identityProfile.kubeletidentity.objectId
