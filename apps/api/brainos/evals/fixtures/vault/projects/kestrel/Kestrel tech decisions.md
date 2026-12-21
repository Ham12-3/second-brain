---
date: 2026-04-18
---
# Kestrel tech decisions

## 2026-03-01: Maps

Mapbox over Google Maps: Mapbox lets us bundle offline map tiles, which riders need in areas with poor signal. Google's terms don't allow offline caching at that scale.

## 2026-03-01: Backend

Started on Firebase for auth and storage.

## 2026-04-18: Backend change

Moved the backend from Firebase to Supabase. We need real SQL for route queries, and Supabase's Postgres has PostGIS.
