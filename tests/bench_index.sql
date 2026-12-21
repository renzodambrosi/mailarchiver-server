-- No changes outside this session. Use only a disposable database.
CREATE TEMP TABLE counts (role text, domains boolean, value text, n bigint, PRIMARY KEY(role,domains,value));
INSERT INTO counts SELECT 'sender',false,'a'||lpad(i::text,7,'0')||'@d'||(i%100)||'.test',1 FROM generate_series(1,500000) i;
CREATE INDEX rank_desc ON counts(role,domains,n DESC,value);
VACUUM ANALYZE counts;
EXPLAIN ANALYZE SELECT value,n FROM counts WHERE role='sender' AND NOT domains ORDER BY n,value LIMIT 101;
CREATE INDEX rank_asc ON counts(role,domains,n,value);
EXPLAIN ANALYZE SELECT value,n FROM counts WHERE role='sender' AND NOT domains ORDER BY n,value LIMIT 101;
