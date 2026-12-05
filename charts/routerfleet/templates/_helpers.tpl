{{/*
Expand the name of the chart.
*/}}
{{- define "routerfleet.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Create a default fully qualified app name.
*/}}
{{- define "routerfleet.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{- define "routerfleet.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end }}

{{- define "routerfleet.labels" -}}
helm.sh/chart: {{ include "routerfleet.chart" . }}
{{ include "routerfleet.selectorLabels" . }}
{{- if .Chart.AppVersion }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{- define "routerfleet.selectorLabels" -}}
app.kubernetes.io/name: {{ include "routerfleet.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{- define "routerfleet.componentLabels" -}}
{{ include "routerfleet.selectorLabels" .root }}
app.kubernetes.io/component: {{ .component }}
{{- end }}

{{/*
The host part of serverAddress. ALLOWED_HOSTS is written without the port, so
HTTP probes have to send the same host.
*/}}
{{- define "routerfleet.hostname" -}}
{{- $host := .Values.serverAddress | toString -}}
{{- if contains ":" $host -}}
{{- first (splitList ":" $host) -}}
{{- else -}}
{{- $host -}}
{{- end -}}
{{- end }}

{{- define "routerfleet.appSecretsName" -}}
{{- default (printf "%s-app-secrets" (include "routerfleet.fullname" .)) .Values.appSecrets.existingSecret -}}
{{- end }}

{{- define "routerfleet.dbSecretName" -}}
{{- if .Values.postgresql.enabled -}}
{{- default (printf "%s-postgres" (include "routerfleet.fullname" .)) .Values.postgresql.auth.existingSecret -}}
{{- else -}}
{{- default (printf "%s-external-db" (include "routerfleet.fullname" .)) .Values.externalDatabase.existingSecret -}}
{{- end -}}
{{- end }}

{{- define "routerfleet.dbHost" -}}
{{- if .Values.postgresql.enabled -}}
{{- printf "%s-postgres" (include "routerfleet.fullname" .) -}}
{{- else -}}
{{- required "externalDatabase.host is required when postgresql.enabled is false" .Values.externalDatabase.host -}}
{{- end -}}
{{- end }}

{{- define "routerfleet.dbPort" -}}
{{- if .Values.postgresql.enabled -}}
5432
{{- else -}}
{{ .Values.externalDatabase.port }}
{{- end -}}
{{- end }}

{{- define "routerfleet.dbName" -}}
{{- if .Values.postgresql.enabled -}}
{{ .Values.postgresql.auth.database }}
{{- else -}}
{{ .Values.externalDatabase.database }}
{{- end -}}
{{- end }}

{{- define "routerfleet.dbUser" -}}
{{- if .Values.postgresql.enabled -}}
{{ .Values.postgresql.auth.username }}
{{- else -}}
{{ .Values.externalDatabase.username }}
{{- end -}}
{{- end }}

{{- define "routerfleet.serviceAccountName" -}}
{{- if .Values.serviceAccount.create -}}
{{- default (include "routerfleet.fullname" .) .Values.serviceAccount.name }}
{{- else -}}
{{- default "default" .Values.serviceAccount.name }}
{{- end -}}
{{- end }}

{{/*
The environment the application's entrypoint expects. It writes
production_settings.py from these values and from the files in /app_secrets.
*/}}
{{- define "routerfleet.appEnv" -}}
- name: SERVER_ADDRESS
  value: {{ .Values.serverAddress | quote }}
- name: DEBUG_MODE
  value: {{ .Values.debug | quote }}
- name: HTTPS_REDIRECT_POLICY
  value: {{ .Values.httpsRedirectPolicy | quote }}
- name: HSTS_ENABLED
  value: {{ .Values.hstsEnabled | quote }}
- name: DATABASE_ENGINE
  value: postgres
- name: COMPOSE_VERSION
  value: "08a"
- name: COMPOSE_TYPE
  value: no-postgres
- name: POSTGRES_HOST
  value: {{ include "routerfleet.dbHost" . | quote }}
- name: POSTGRES_PORT
  value: {{ include "routerfleet.dbPort" . | quote }}
- name: POSTGRES_DB
  value: {{ include "routerfleet.dbName" . | quote }}
- name: POSTGRES_USER
  value: {{ include "routerfleet.dbUser" . | quote }}
- name: POSTGRES_PASSWORD
  valueFrom:
    secretKeyRef:
      name: {{ include "routerfleet.dbSecretName" . }}
      key: password
- name: TZ
  value: {{ .Values.timezone | quote }}
{{- end }}
