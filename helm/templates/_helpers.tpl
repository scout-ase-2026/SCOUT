{{/*
Common labels applied to every resource.
*/}}
{{- define "gravitino-playground.labels" -}}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version | replace "+" "_" }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/part-of: gravitino-playground
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{/*
Selector labels for a component.
Usage: {{ include "gravitino-playground.selectorLabels" (dict "component" "mysql" "context" .) }}
*/}}
{{- define "gravitino-playground.selectorLabels" -}}
app: {{ .component }}
app.kubernetes.io/instance: {{ .context.Release.Name }}
{{- end }}

{{/*
Returns the FQDN for a service within the release namespace.
Usage: {{ include "gravitino-playground.fqdn" (dict "service" "hive" "context" .) }}
*/}}
{{- define "gravitino-playground.fqdn" -}}
{{- printf "%s.%s.svc.%s" .service .context.Release.Namespace .context.Values.global.clusterDomain -}}
{{- end }}

{{/* Per-service FQDN convenience wrappers */}}
{{- define "gravitino-playground.hiveFQDN" -}}
{{- include "gravitino-playground.fqdn" (dict "service" "hive" "context" .) -}}
{{- end }}

{{- define "gravitino-playground.mysqlFQDN" -}}
{{- include "gravitino-playground.fqdn" (dict "service" "mysql" "context" .) -}}
{{- end }}

{{- define "gravitino-playground.postgresqlFQDN" -}}
{{- include "gravitino-playground.fqdn" (dict "service" "postgresql" "context" .) -}}
{{- end }}

{{- define "gravitino-playground.gravitinoFQDN" -}}
{{- include "gravitino-playground.fqdn" (dict "service" "gravitino" "context" .) -}}
{{- end }}

{{- define "gravitino-playground.keycloakFQDN" -}}
{{- include "gravitino-playground.fqdn" (dict "service" "keycloak" "context" .) -}}
{{- end }}

{{- define "gravitino-playground.hdfsFQDN" -}}
{{- include "gravitino-playground.fqdn" (dict "service" "hdfs" "context" .) -}}
{{- end }}

{{- define "gravitino-playground.rangerFQDN" -}}
{{- include "gravitino-playground.fqdn" (dict "service" "ranger" "context" .) -}}
{{- end }}

{{- define "gravitino-playground.prometheusFQDN" -}}
{{- include "gravitino-playground.fqdn" (dict "service" "prometheus" "context" .) -}}
{{- end }}

{{- define "gravitino-playground.unitycatalogFQDN" -}}
{{- include "gravitino-playground.fqdn" (dict "service" "unitycatalog" "context" .) -}}
{{- end }}

{{- define "gravitino-playground.polarisFQDN" -}}
{{- include "gravitino-playground.fqdn" (dict "service" "polaris" "context" .) -}}
{{- end }}

{{- define "gravitino-playground.dorisFQDN" -}}
{{- include "gravitino-playground.fqdn" (dict "service" "doris" "context" .) -}}
{{- end }}

{{/*
Name of the aggregated credentials Secret.
*/}}
{{- define "gravitino-playground.secretName" -}}
{{- printf "%s-credentials" .Release.Name -}}
{{- end }}

{{/*
Renders a busybox init container that waits for TCP endpoints.
Usage:
  {{- include "gravitino-playground.waitForInitContainer" (dict
      "name" "wait-for-deps"
      "deps" (list
          (dict "label" "MySQL" "host" (include "gravitino-playground.mysqlFQDN" .) "port" "3306")
      )
      "context" .
  ) | nindent 8 }}
*/}}
{{- define "gravitino-playground.waitForInitContainer" -}}
- name: {{ .name }}
  image: {{ .context.Values.global.busybox.repository }}:{{ .context.Values.global.busybox.tag }}
  imagePullPolicy: {{ .context.Values.global.busybox.pullPolicy }}
  command:
    - sh
    - -c
    - |
      {{- range .deps }}
      echo "Waiting for {{ .label }}..."
      until nc -z {{ .host }} {{ .port }}; do sleep 2; done
      {{- end }}
      echo "All dependencies are ready!"
{{- end }}
