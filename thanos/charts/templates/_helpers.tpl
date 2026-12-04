{{/*
Generic plugin name
*/}}
{{- define "release.name" -}}
{{- printf "%s" $.Release.Name | trunc 50 | trimSuffix "-" -}}
{{- end}}

{{/* Generate plugin specific labels */}}
{{- define "plugin.labels" -}}
plugindefinition: thanos 
plugin: {{ $.Release.Name }}
{{- if .Values.global.commonLabels }}
{{ tpl (toYaml .Values.global.commonLabels) . }}
{{- end }}
{{- end }}

{{/* Base labels to be glued on everything */}}
{{- define "thanosParent.labels" -}}
app.kubernetes.io/managed-by: {{ .Release.Service }}
release: {{ $.Release.Name | quote }}
{{- end }}

{{/* Object Store Secret Name */}}
{{- define "thanos.objectStoreSecretName" -}}
{{- if .Values.thanos.existingObjectStoreSecret.name -}}
{{ tpl .Values.thanos.existingObjectStoreSecret.name . }}
{{- else -}}
kube-monitoring-prometheus
{{- end }}
{{- end }}

{{/* Object Store Config File Name */}}
{{- define "thanos.objectStoreConfigFile" -}}
{{- if .Values.thanos.existingObjectStoreSecret.configFile -}}
{{ tpl .Values.thanos.existingObjectStoreSecret.configFile . }}
{{- else -}}
object-storage-configs.yaml
{{- end }}
{{- end }}

{{/*
Perses datasource URL for Thanos Query.
- thanos.query.enabled:          http://<release>-query.<namespace>.svc:10902/thanos
- thanosCommunity.query.enabled: http://<fullname>-query.<namespace>.svc:<httpPort>[/<route-prefix>]
  (name and namespace from the subchart, prefix from --web.route-prefix in extraArgs)
*/}}
{{- define "thanos.query.datasourceURL" -}}
{{- if .Values.thanos.query.enabled -}}
{{- printf "http://%s-query.%s.svc:10902/thanos" (include "release.name" .) .Release.Namespace -}}
{{- else -}}
{{- $tc := .Values.thanosCommunity -}}
{{- $ctx := dict "Values" $tc "Chart" (dict "Name" "thanosCommunity") "Release" .Release -}}
{{- $prefix := "" -}}
{{- range $tc.query.extraArgs -}}
{{- if hasPrefix "--web.route-prefix=" (toString .) }}{{ $prefix = trimAll "/" (trimPrefix "--web.route-prefix=" (toString .)) }}{{ end -}}
{{- end -}}
{{- printf "http://%s.%s.svc:%v" (include "thanos.compName" (list $ctx "query")) (include "thanos.namespace" $ctx) $tc.query.service.httpPort -}}
{{- with $prefix }}/{{ . }}{{ end -}}
{{- end -}}
{{- end -}}

{{- define "thanos.annotations" -}}
{{- if or .base .service }}
annotations:
{{- with .base }}
{{- toYaml . | nindent 2 }}
{{- end }}
{{- with .service }}
{{- toYaml . | nindent 2 }}
{{- end }}
{{- end }}
{{- end }}
