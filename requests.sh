curl -X POST http://127.0.0.1:8000/api/v1/users \
  -H "Content-Type: application/json" \
  -d '{"external_id":"u1","vk_user_id":123456,"timezone":"Europe/Moscow","access_token":"demo_token"}'

curl -X PUT http://127.0.0.1:8000/api/v1/users/1/settings \
  -H "Content-Type: application/json" \
  -d '{"intervals":[60,15,5],"quiet_start":"23:00","quiet_end":"08:00","keywords":["врач","срочно","семья","дедлайн"],"group_enabled":true,"group_window_min":120,"digest_enabled":true}'

curl -X POST http://127.0.0.1:8000/api/v1/users/1/events/sync \
  -H "Content-Type: application/json" \
  -d '[{"external_id":"ev1","title":"Созвон","start_at":"2026-12-21T10:00:00+00:00","end_at":"2026-12-21T11:00:00+00:00","status":"confirmed"}]'

curl http://127.0.0.1:8000/api/v1/users/1/history/events

curl http://127.0.0.1:8000/api/v1/users/1/history/notifications