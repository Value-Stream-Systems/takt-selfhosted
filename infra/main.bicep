// Takt in your own Azure subscription: everything it needs, in one resource group.
//
// Deployed twice by scripts/install.ps1. The first pass (deployApp=false) creates the
// registry and the surroundings; the image is then built into the registry; the second
// pass (deployApp=true) starts the application from it. Running it again changes only
// what differs, so the same file serves for a change of settings.
//
// Needs Owner on the resource group (or Contributor plus Role Based Access Control
// Administrator): the application is given the right to pull its image from the registry.

@description('Short name for this installation: lower-case letters and digits. Names every resource.')
@minLength(2)
@maxLength(16)
param name string = 'takt'

param location string = resourceGroup().location

@description('false: registry and surroundings only. true: the application as well; the image must be in the registry.')
param deployApp bool = false

@description('Tag of the takt image in the registry.')
param imageTag string = 'latest'

@description('all: scheduler, planner, floor and warehouse. warehouse: Takt Warehouse on its own.')
@allowed([ 'all', 'warehouse' ])
param modules string = 'all'

@description('IANA time zone of the site, e.g. America/Chicago. "Today", shifts and cut-offs follow it.')
param timeZone string = 'America/New_York'

@description('Address users open, if you put Takt on your own domain (https://takt.example.com). Blank: the address Azure gives it.')
param publicUrl string = ''

// Business Central online. Blank: Takt starts on its built-in demo data.
param bcTenantId string = ''
param bcEnvironment string = 'Production'
param bcCompany string = ''
param bcClientId string = ''
@secure()
param bcClientSecret string = ''

// Sign-in with your own Microsoft Entra ID. Blank entraClientId: NO sign-in, anyone who
// can reach the address can use Takt.
param entraClientId string = ''
@secure()
param entraClientSecret string = ''
@description('Your tenant id (a GUID). Only accounts of this tenant can sign in.')
param entraTenantId string = ''

// Azure OpenAI, optional: briefings, explanations and questions in plain words.
param azureAiEndpoint string = ''
param azureAiDeployment string = 'gpt-4o'
@secure()
param azureAiApiKey string = ''

var suffix = uniqueString(resourceGroup().id)
var registryName = take('${name}${suffix}', 50)
var storageName = toLower(take('${name}${suffix}', 24))
var appName = name
var acrPullRole = subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '7f951dda-4ed3-4680-a7ca-43fe172d538d')

resource registry 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: registryName
  location: location
  sku: { name: 'Basic' }
  properties: { adminUserEnabled: false }
}

// what the application runs as: its only right is to pull images from the registry above
resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${name}-identity'
  location: location
}

resource pull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(registry.id, identity.id, acrPullRole)
  scope: registry
  properties: {
    roleDefinitionId: acrPullRole
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: '${name}-logs'
  location: location
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: 30
  }
}

// Takt's own data: pins, settings, floor capture, warehouse work, scanner pairings
resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: storageName
  location: location
  sku: { name: 'Standard_LRS' }
  kind: 'StorageV2'
  properties: {
    allowBlobPublicAccess: false
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
  }
}

resource fileServices 'Microsoft.Storage/storageAccounts/fileServices@2023-05-01' = {
  parent: storage
  name: 'default'
  properties: {
    shareDeleteRetentionPolicy: { enabled: true, days: 14 }
  }
}

resource share 'Microsoft.Storage/storageAccounts/fileServices/shares@2023-05-01' = {
  parent: fileServices
  name: 'taktdata'
  properties: { shareQuota: 5 }
}

resource env 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: '${name}-env'
  location: location
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logs.properties.customerId
        sharedKey: logs.listKeys().primarySharedKey
      }
    }
  }
}

resource envStorage 'Microsoft.App/managedEnvironments/storages@2024-03-01' = {
  parent: env
  name: 'taktdata'
  properties: {
    azureFile: {
      accountName: storage.name
      accountKey: storage.listKeys().keys[0].value
      shareName: share.name
      accessMode: 'ReadWrite'
    }
  }
}

var defaultUrl = 'https://${appName}.${env.properties.defaultDomain}'

resource app 'Microsoft.App/containerApps@2024-03-01' = if (deployApp) {
  name: appName
  location: location
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identity.id}': {} }
  }
  dependsOn: [ pull ]
  properties: {
    managedEnvironmentId: env.id
    configuration: {
      ingress: {
        external: true
        targetPort: 8000
        transport: 'auto'
        allowInsecure: false
      }
      registries: [
        {
          server: registry.properties.loginServer
          identity: identity.id
        }
      ]
      // a secret may not be empty, so one that is not used holds the word "unset"
      secrets: [
        { name: 'bc-client-secret', value: empty(bcClientSecret) ? 'unset' : bcClientSecret }
        { name: 'entra-client-secret', value: empty(entraClientSecret) ? 'unset' : entraClientSecret }
        { name: 'azure-ai-api-key', value: empty(azureAiApiKey) ? 'unset' : azureAiApiKey }
      ]
    }
    template: {
      containers: [
        {
          name: 'takt'
          image: '${registry.properties.loginServer}/takt:${imageTag}'
          resources: {
            cpu: json('1.0')
            memory: '2Gi'
          }
          env: [
            { name: 'HOME', value: '/data' }
            { name: 'TZ', value: timeZone }
            { name: 'TAKT_MODULES', value: modules }
            { name: 'BC_TENANT_ID', value: bcTenantId }
            { name: 'BC_ENVIRONMENT', value: bcEnvironment }
            { name: 'BC_COMPANY', value: bcCompany }
            { name: 'BC_CLIENT_ID', value: bcClientId }
            { name: 'BC_CLIENT_SECRET', secretRef: 'bc-client-secret' }
            { name: 'TAKT_ENTRA_CLIENT_ID', value: entraClientId }
            { name: 'TAKT_ENTRA_TENANT_ID', value: entraTenantId }
            { name: 'TAKT_ENTRA_CLIENT_SECRET', secretRef: 'entra-client-secret' }
            { name: 'TAKT_PUBLIC_URL', value: empty(publicUrl) ? defaultUrl : publicUrl }
            { name: 'AZURE_AI_ENDPOINT', value: azureAiEndpoint }
            { name: 'AZURE_AI_DEPLOYMENT', value: azureAiDeployment }
            { name: 'AZURE_AI_API_KEY', secretRef: 'azure-ai-api-key' }
          ]
          volumeMounts: [
            {
              volumeName: 'taktdata'
              mountPath: '/data'
            }
          ]
        }
      ]
      // Exactly one copy. The schedule is held in memory and the data files are SQLite:
      // a second copy would show a different plan and fight over the files.
      scale: {
        minReplicas: 1
        maxReplicas: 1
      }
      volumes: [
        {
          name: 'taktdata'
          storageType: 'AzureFile'
          storageName: envStorage.name
          // SQLite on a network share needs its byte-range locks kept local
          mountOptions: 'nobrl'
        }
      ]
    }
  }
}

output registryName string = registry.name
output registryServer string = registry.properties.loginServer
output storageAccount string = storage.name
output appName string = appName
output url string = defaultUrl
