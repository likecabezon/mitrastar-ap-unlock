#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "driver/uart.h"
#include "driver/gpio.h"

// ============================================================================
//  Puente UART PC <-> Router con CAMBIO DE BAUD DINAMICO por comando en banda.
//
//  UART0 = lado PC (USB / /dev/ttyUSB0)      UART2 = lado Router (GPIO4/5)
//
//  Normalmente reenvia todo byte a byte (transparente). Pero si en el flujo
//  PC->ESP32 aparece la SECUENCIA DE CONTROL:
//        MAGIC(8 bytes) + baud(4 bytes LE) + checksum(1 byte = XOR de los 4)
//  el ESP32 NO la reenvia al router: cambia el baud de SUS DOS UARTs al valor
//  pedido. Asi el PC puede subir la velocidad (p.ej. para 'loadx <addr> <baud>'
//  de U-Boot) sin reflashear, y volver a bajarla al terminar.
//
//  El MAGIC de 8 bytes es tan raro que la probabilidad de aparecer por azar en
//  una transferencia binaria (~4 MB) es despreciable (~2^-64 por posicion).
// ============================================================================

#define BUF_SIZE        (1024)
#define ROUTER_TX_PIN   4   // -> RX del Router
#define ROUTER_RX_PIN   5   // <- TX del Router
#define DEFAULT_BAUD    115200

// Secuencia magica (8 bytes). Debe coincidir con la del host (xsend.py).
static const uint8_t MAGIC[8] = {0xAA,0x55,0xAA,0x55,0xDE,0xAD,0xBE,0xEF};
#define FRAME_EXTRA 5   // 4 bytes baud (LE) + 1 checksum

// Estados del detector de la secuencia de control
enum { ST_SCAN = 0, ST_FRAME };

static void cambiar_velocidad(uart_port_t uart_num, uint32_t nuevos_baudios) {
    uart_wait_tx_done(uart_num, pdMS_TO_TICKS(2000));  // vaciar TX antes de cambiar
    uart_set_baudrate(uart_num, nuevos_baudios);
    // (no imprimimos por UART0: eso iria al PC y ensuciaria el flujo)
}

void app_main(void) {
    // UART0 (PC)
    uart_config_t uart0_config = {
        .baud_rate = DEFAULT_BAUD, .data_bits = UART_DATA_8_BITS,
        .parity = UART_PARITY_DISABLE, .stop_bits = UART_STOP_BITS_1,
        .flow_ctrl = UART_HW_FLOWCTRL_DISABLE, .source_clk = UART_SCLK_DEFAULT,
    };
    uart_driver_install(UART_NUM_0, BUF_SIZE * 4, 0, 0, NULL, 0);
    uart_param_config(UART_NUM_0, &uart0_config);

    // UART2 (Router)
    uart_config_t uart2_config = {
        .baud_rate = DEFAULT_BAUD, .data_bits = UART_DATA_8_BITS,
        .parity = UART_PARITY_DISABLE, .stop_bits = UART_STOP_BITS_1,
        .flow_ctrl = UART_HW_FLOWCTRL_DISABLE, .source_clk = UART_SCLK_DEFAULT,
    };
    uart_driver_install(UART_NUM_2, BUF_SIZE * 4, 0, 0, NULL, 0);
    uart_param_config(UART_NUM_2, &uart2_config);
    uart_set_pin(UART_NUM_2, ROUTER_TX_PIN, ROUTER_RX_PIN, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE);

    uint8_t in[BUF_SIZE];      // bytes leidos del PC
    uint8_t out[BUF_SIZE];     // bytes a reenviar al router (tras filtrar control)
    uint8_t from_router[BUF_SIZE];

    // Estado del detector de la secuencia de control (persiste entre lecturas)
    int   state   = ST_SCAN;
    int   magpos  = 0;                 // cuantos bytes del MAGIC llevamos casados
    uint8_t frame[FRAME_EXTRA];
    int   framepos = 0;

    while (1) {
        // ---- PC -> (filtro control) -> Router ----
        int n = uart_read_bytes(UART_NUM_0, in, BUF_SIZE, 0);
        if (n > 0) {
            int oi = 0;  // indice en out[]
            for (int i = 0; i < n; i++) {
                uint8_t b = in[i];
                if (state == ST_FRAME) {
                    frame[framepos++] = b;
                    if (framepos == FRAME_EXTRA) {
                        uint8_t cks = frame[0]^frame[1]^frame[2]^frame[3];
                        if (cks == frame[4]) {
                            uint32_t baud = (uint32_t)frame[0] | ((uint32_t)frame[1]<<8)
                                          | ((uint32_t)frame[2]<<16) | ((uint32_t)frame[3]<<24);
                            // primero vaciamos lo pendiente hacia el router
                            if (oi > 0) { uart_write_bytes(UART_NUM_2, (const char*)out, oi); oi = 0; }
                            // cambiamos router y luego PC (el PC cambiara su baud despues)
                            cambiar_velocidad(UART_NUM_2, baud);
                            cambiar_velocidad(UART_NUM_0, baud);
                        } else {
                            // checksum malo: no era control -> reenviar MAGIC+frame como datos
                            for (int k = 0; k < 8; k++)           out[oi++] = MAGIC[k];
                            for (int k = 0; k < FRAME_EXTRA; k++) out[oi++] = frame[k];
                        }
                        state = ST_SCAN; magpos = 0; framepos = 0;
                    }
                    continue;
                }
                // ST_SCAN: intentamos casar el MAGIC
                if (b == MAGIC[magpos]) {
                    magpos++;
                    if (magpos == 8) { state = ST_FRAME; framepos = 0; }
                    // byte retenido (no se reenvia todavia)
                } else {
                    // fallo: volcar los bytes de MAGIC retenidos (eran datos reales)
                    for (int k = 0; k < magpos; k++) out[oi++] = MAGIC[k];
                    magpos = 0;
                    // este byte puede iniciar un nuevo MAGIC
                    if (b == MAGIC[0]) magpos = 1;
                    else               out[oi++] = b;
                }
            }
            if (oi > 0) uart_write_bytes(UART_NUM_2, (const char*)out, oi);
        }

        // ---- Router -> PC (siempre transparente) ----
        int m = uart_read_bytes(UART_NUM_2, from_router, BUF_SIZE, 0);
        if (m > 0) uart_write_bytes(UART_NUM_0, (const char*)from_router, m);

        vTaskDelay(1);  // cede CPU (resetea WDT). Con FREERTOS_HZ=1000 = 1 ms.
    }
}
