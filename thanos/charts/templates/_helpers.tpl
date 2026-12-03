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
Normalizes a Thanos web prefix the way Thanos Query does ("/" + trim "/"), returning "" for the root.
*/}}
{{- define "thanos.query.normalizePrefix" -}}
{{- $p := trimAll "/" (toString .) -}}
{{- if $p -}}/{{ $p }}{{- end -}}
{{- end -}}

{{/*
In-cluster URL of the Thanos Query HTTP API used by the Perses datasource.
The legacy Query serves under thanos.query.web.routePrefix (default /thanos). The thanosCommunity
Query serves under --web.route-prefix from thanosCommunity.query.extraArgs, falling back to
--web.external-prefix, and at / if neither is set.
*/}}
{{- define "thanos.query.datasourceURL" -}}
{{- if .Values.thanos.query.enabled -}}
{{- $prefix := include "thanos.query.normalizePrefix" (default "/thanos" .Values.thanos.query.web.routePrefix) -}}
{{- printf "http://%s-query.%s.svc:10902%s" (include "release.name" .) .Release.Namespace $prefix -}}
{{- else -}}
{{- $tc := .Values.thanosCommunity -}}
{{- $name := default "thanosCommunity" $tc.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- $fullname := "" -}}
{{- if $tc.fullnameOverride -}}
{{- $fullname = $tc.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- else if contains $name .Release.Name -}}
{{- $fullname = .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- $fullname = printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- $service := printf "%s-query" $fullname | trunc 63 | trimSuffix "-" -}}
{{- $namespace := default .Release.Namespace $tc.namespaceOverride -}}
{{- $args := $tc.query.extraArgs | default list -}}
{{- $route := "" -}}
{{- $external := "" -}}
{{- range $i, $arg := $args -}}
{{- $arg = toString $arg -}}
{{- $next := "" -}}
{{- if lt (add1 $i) (len $args) -}}
{{- $next = toString (index $args (add1 $i)) -}}
{{- end -}}
{{- if hasPrefix "--web.route-prefix=" $arg -}}
{{- $route = trimPrefix "--web.route-prefix=" $arg -}}
{{- else if eq $arg "--web.route-prefix" -}}
{{- $route = $next -}}
{{- else if hasPrefix "--web.external-prefix=" $arg -}}
{{- $external = trimPrefix "--web.external-prefix=" $arg -}}
{{- else if eq $arg "--web.external-prefix" -}}
{{- $external = $next -}}
{{- end -}}
{{- end -}}
{{- $prefix := include "thanos.query.normalizePrefix" (default $external $route) -}}
{{- printf "http://%s.%s.svc:%v%s" $service $namespace $tc.query.service.httpPort $prefix -}}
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
