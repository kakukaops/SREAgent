package router

import (
	"io"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/ccfos/nightingale/v6/models"
	"github.com/gin-gonic/gin"
)

func TestSRENativeProxyRoundTrip(t *testing.T) {
	for _, tc := range []struct {
		id                           int64
		plugin, route, content, body string
	}{
		{7, models.PROMETHEUS, "7/api/v1/query", "application/x-www-form-urlencoded", "query=up&time=10"},
		{9, models.ELASTICSEARCH, "9/events/_search?allow_partial_search_results=false", "application/json", `{"size":1}`},
	} {
		t.Run(tc.plugin, func(t *testing.T) {
			payload := strings.Repeat("x", 512<<10)
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				body, _ := io.ReadAll(r.Body)
				if string(body) != tc.body || r.URL.RequestURI() != "/base/"+tc.route[2:] || r.Header.Get("Authorization") != "Bearer upstream" ||
					r.Header.Get("X-User-Token") != "" {
					t.Error("upstream request mismatch")
				}
				w.Header().Set("Content-Length", strconv.Itoa(len(payload)))
				if _, err := io.WriteString(w, payload); err != nil {
					t.Error(err)
				}
			}))
			defer server.Close()
			ds := &models.Datasource{Id: tc.id, Status: "enabled", PluginType: tc.plugin,
				HTTPJson: models.HTTP{MaxIdleConnsPerHost: 100, Timeout: 10000, DialTimeout: 10000, Url: server.URL + "/base", Headers: map[string]string{"Authorization": "Bearer upstream"}}}
			rt := proxyRound6Router(t, ds)
			engine := gin.New()
			engine.POST("/api/n9e/proxy/:id/*url", rt.dsProxy)
			proxy := httptest.NewServer(engine)
			defer proxy.Close()
			client := proxy.Client()
			client.Timeout = 5 * time.Second
			call := func() int {
				r, err := http.NewRequestWithContext(t.Context(), "POST", proxy.URL+"/api/n9e/proxy/"+tc.route, strings.NewReader(tc.body))
				if err != nil {
					t.Error(err)
					return 0
				}
				r.Close = true // urllib.request uses one connection per request.
				r.Header.Set("Content-Type", tc.content)
				r.Header.Set("Accept-Encoding", "identity")
				r.Header.Set("X-User-Token", "nightingale-token")
				res, err := client.Do(r)
				if err != nil {
					t.Error(err)
					return 0
				}
				defer res.Body.Close()
				body, err := io.ReadAll(res.Body)
				if err != nil || (res.StatusCode == 200 && string(body) != payload) {
					t.Errorf("incomplete response: %d bytes, %v", len(body), err)
				}
				return res.StatusCode
			}
			var wg sync.WaitGroup
			start := time.Now()
			for range 8 {
				wg.Go(func() {
					for range 4 {
						if status := call(); status != 200 {
							t.Errorf("read status %d", status)
						}
					}
				})
			}
			wg.Wait()
			t.Logf("32 reads, 8 workers, 512 KiB each: %s", time.Since(start))
		})
	}
}
