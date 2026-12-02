---
title: Greenhouse External Plugin
---

This directory contains the Greenhouse plugin definition and Helm chart for hosting an external plugin bundle.

# Greenhouse External Plugin

The Greenhouse External Plugin hosts a static JavaScript module built with `@cloudoperators/create-greenhouse-plugin` and serves it via nginx. The bundle is exposed as a single `index.js` file that can be loaded by the Greenhouse dashboard as an external plugin.

The plugin image is built from the `@cloudoperators/create-greenhouse-plugin` npm package and published to the GitHub Container Registry. The service is exposed within Greenhouse using the `greenhouse.sap/expose` annotation.
